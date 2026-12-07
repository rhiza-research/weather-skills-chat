"""Helpers for model-facing message content (vs UI serialization)."""

from __future__ import annotations

import html
import json
import re
from copy import deepcopy
from typing import Any, Optional
from uuid import uuid4

# Skill / tool result fields that are useful for the UI but not the model.
# ``argv`` repeats the arguments of the model's own tool call, which it already has.
_INFRA_KEYS = frozenset({"cwd", "sandlock", "landlock_backend", "argv"})

# Cap noisy skill stdout/stderr so one tool cannot blow the context window.
_MAX_STREAM_CHARS = 12_000

_DETAILS_RE = re.compile(
    r'<details\s+type="(?:tool_calls|reasoning|code_interpreter)"[^>]*>.*?</details>',
    re.IGNORECASE | re.DOTALL,
)

_DETAILS_BLOCK_RE = re.compile(
    r"<details\s+([^>]*)>(.*?)</details>",
    re.IGNORECASE | re.DOTALL,
)

# Legacy client ``processDetails`` / model-echoed XML tool markup.
_LEGACY_TOOL_CALL_RE = re.compile(
    r"<tool_calls\s+([^>]*?)(?:\s*/>|>\s*)",
    re.IGNORECASE,
)


def strip_message_details_for_tasks(messages: Optional[list[dict]]) -> list[dict]:
    """Copy messages with UI ``<details>`` blocks removed for title/tag tasks."""
    out: list[dict] = []
    for message in messages or []:
        copied = dict(message)
        content = copied.get("content")
        if isinstance(content, str):
            content = _DETAILS_RE.sub("", content)
            content = re.sub(r"\n{3,}", "\n\n", content).strip()
            copied["content"] = content
        out.append(copied)
    return out


def serialize_content_blocks_for_model(content_blocks: list[dict]) -> str:
    """Plain text from content blocks — no UI ``<details>`` chrome."""
    parts: list[str] = []
    for block in content_blocks or []:
        btype = block.get("type")
        if btype in ("text", "reasoning", "solution"):
            text = (block.get("content") or "").strip()
            if text:
                parts.append(text)
    return "\n".join(parts).strip()


def content_blocks_to_messages(content_blocks: list[dict]) -> list[dict]:
    """The running turn's content blocks as model messages, one assistant message per step.

    expand_assistant_content_to_messages rebuilds the same messages from the
    stored chat on later turns. They must stay identical: the provider's
    prompt cache holds what was sent while the turn ran.
    """
    messages = []
    temp_blocks = []
    for block in content_blocks:
        if block["type"] == "tool_calls":
            messages.append(
                {
                    "role": "assistant",
                    "content": serialize_content_blocks_for_model(temp_blocks) or None,
                    "tool_calls": block.get("content"),
                }
            )
            for result in block.get("results", []):
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": result["tool_call_id"],
                        "content": compact_tool_result_for_model(result.get("content")),
                    }
                )
            temp_blocks = []
        else:
            temp_blocks.append(block)

    if temp_blocks:
        content = serialize_content_blocks_for_model(temp_blocks)
        if content:
            messages.append({"role": "assistant", "content": content})
    return messages


def _truncate_stream(text: str, limit: int = _MAX_STREAM_CHARS) -> str:
    if not isinstance(text, str) or len(text) <= limit:
        return text
    omitted = len(text) - limit
    return text[:limit] + f"\n...[truncated {omitted} chars]"


def _compact_skill_dict(data: dict) -> dict:
    compact = {
        k: v for k, v in data.items() if k not in _INFRA_KEYS and k != "stderr"
    }
    ok = data.get("ok")
    exit_code = data.get("exit_code")
    success = ok is True or (ok is None and exit_code == 0)

    if not success:
        if "stderr" in data:
            compact["stderr"] = data["stderr"]
        # Preserve ok/exit_code for failures even if filtered above
        if "ok" in data:
            compact["ok"] = data["ok"]
        if "exit_code" in data:
            compact["exit_code"] = data["exit_code"]

    for key in ("stdout", "stderr"):
        if key in compact and isinstance(compact[key], str):
            compact[key] = _truncate_stream(compact[key])

    return compact


def _looks_like_skill_result(data: dict) -> bool:
    return any(k in data for k in ("ok", "exit_code", "stdout", "stderr", "script"))


def compact_tool_result_for_model(content: Any) -> str:
    """Shrink tool result strings sent as ``role: tool`` content.

    Success skill results drop stderr and sandbox infra. Failures keep stderr.
    Long streams are truncated. Non-skill payloads get a length cap only.
    """
    if content is None:
        return ""

    if isinstance(content, (dict, list)):
        raw = content
        text = None
    elif isinstance(content, str):
        text = content
        raw = None
        stripped = content.strip()
        if stripped.startswith("{") or stripped.startswith("["):
            try:
                raw = json.loads(stripped)
            except Exception:
                raw = None
    else:
        return _truncate_stream(str(content))

    if isinstance(raw, dict) and _looks_like_skill_result(raw):
        return json.dumps(_compact_skill_dict(raw), indent=2)

    if isinstance(raw, (dict, list)):
        encoded = json.dumps(raw, indent=2)
        return _truncate_stream(encoded, limit=_MAX_STREAM_CHARS * 2)

    if text is None:
        return ""
    return _truncate_stream(text, limit=_MAX_STREAM_CHARS * 2)


# What one tool call may add to the saved chat. The model's copy is cut much shorter above; this
# one is only read by a person opening the tool call. A skill once printed 45 MB.
_MAX_SAVED_STREAM_CHARS = 25_000


def tool_result_for_chat(result: Any) -> Any:
    """Serialize a tool result as it is saved in the chat, cutting text too long to read.

    A skill result keeps its shape, so stderr and exit_code survive a huge stdout.
    """
    if isinstance(result, dict) and _looks_like_skill_result(result):
        result = {k: _truncate_stream(v, _MAX_SAVED_STREAM_CHARS) for k, v in result.items()}
        return json.dumps(result, indent=2)
    if isinstance(result, (dict, list)):
        result = json.dumps(result, indent=2)
    return _truncate_stream(result, _MAX_SAVED_STREAM_CHARS * 2)


def deepcopy_messages(messages: list[dict]) -> list[dict]:
    """Deep-copy chat messages so upstream transforms cannot mutate the loop."""
    return deepcopy(messages or [])


def _latest_tool_calls_block(content_blocks: list[dict] | None) -> dict | None:
    for block in reversed(content_blocks or []):
        if block.get("type") == "tool_calls":
            return block
    return None


def read_artifact_image_urls(
    content_blocks: list[dict] | None, *, latest_only: bool = False
) -> list[str]:
    """Data-URL images from approved ``read_artifact`` tool results."""
    blocks = content_blocks or []
    if latest_only:
        latest = _latest_tool_calls_block(blocks)
        blocks = [latest] if latest else []
    urls: list[str] = []
    for block in blocks:
        if block.get("type") != "tool_calls":
            continue
        names = {
            call.get("id"): (call.get("function") or {}).get("name")
            for call in block.get("content") or []
            if isinstance(call, dict)
        }
        for result in block.get("results") or []:
            if not isinstance(result, dict):
                continue
            if names.get(result.get("tool_call_id")) != "read_artifact":
                continue
            for item in result.get("files") or []:
                if isinstance(item, str) and item.startswith("data:image"):
                    urls.append(item)
    return urls


def attach_read_artifact_images(
    messages: list[dict] | None, content_blocks: list[dict] | None
) -> list[dict]:
    """Append approved ``read_artifact`` images after the latest tool wave.

    Tool messages are text-only. Splicing pixels onto an earlier user turn
    does not work: the model has already read that turn and will not go
    back. A new user message after the tool results is the same vision
    shape as a chat-bar image, and models do look at it.

    Only the just-finished tool wave is used. Replaying an earlier
    read_artifact snapshot after a later ``plot`` makes the model think
    the file never changed.
    """
    messages = list(messages or [])
    urls = []
    seen = set()
    for url in read_artifact_image_urls(content_blocks, latest_only=True):
        if url not in seen:
            urls.append(url)
            seen.add(url)
    if not urls:
        return messages
    parts: list[dict] = [
        {
            "type": "text",
            "text": (
                "The image from the approved read_artifact call is attached. "
                "Use it as your view of that file."
            ),
        }
    ]
    for url in urls:
        parts.append({"type": "image_url", "image_url": {"url": url}})
    messages.append({"role": "user", "content": parts})
    return messages


def _parse_html_attrs(attr_str: str) -> dict[str, str]:
    return dict(re.findall(r'(\w+)="([^"]*)"', attr_str or ""))


def _decode_attr_value(raw: Optional[str]) -> Any:
    """HTML-unescape a details attribute and JSON-decode when possible."""
    text = html.unescape(raw or "")
    if not text:
        return ""
    try:
        return json.loads(text)
    except Exception:
        return text


def _tool_arguments_string(value: Any) -> str:
    if value is None or value == "":
        return "{}"
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return "{}"
        # Already a JSON object/array string.
        if stripped[0] in "{[":
            return stripped
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, (dict, list)):
                return json.dumps(parsed)
            if isinstance(parsed, str) and parsed.strip()[:1] in "{[":
                return parsed
        except Exception:
            pass
        return json.dumps({"_raw": value})
    if isinstance(value, (dict, list)):
        return json.dumps(value)
    return json.dumps(value)


def _reasoning_text(body: str) -> str:
    """A stored reasoning block's text, without the summary and the "> " quoting."""
    body = re.sub(r"<summary>.*?</summary>", "", body, count=1, flags=re.DOTALL)
    return "\n".join(
        line[2:] if line.startswith("> ") else "" if line == ">" else line
        for line in body.strip().splitlines()
    )


def _segment_assistant_content(content: str) -> list[dict]:
    """Split UI assistant HTML into text / reasoning / tool_calls segments (order preserved)."""
    segments: list[dict] = []

    def push_text(text: str):
        if not text:
            return
        text = re.sub(r"</?tool_calls\s*/?>", "", text, flags=re.IGNORECASE)
        if text.strip():
            segments.append({"type": "text", "content": text})

    def push_legacy_tools_from_text(text: str):
        if "<tool_calls" not in text:
            push_text(text)
            return
        cursor = 0
        for match in _LEGACY_TOOL_CALL_RE.finditer(text):
            push_text(text[cursor : match.start()])
            cursor = match.end()
            attrs = _parse_html_attrs(match.group(1))
            if attrs.get("name"):
                segments.append({"type": "tool_calls", "attrs": attrs})
        push_text(text[cursor:])

    pos = 0
    for match in _DETAILS_BLOCK_RE.finditer(content):
        push_legacy_tools_from_text(content[pos : match.start()])
        pos = match.end()
        attrs = _parse_html_attrs(match.group(1))
        dtype = (attrs.get("type") or "").lower()
        if dtype == "tool_calls":
            segments.append({"type": "tool_calls", "attrs": attrs})
        elif dtype == "reasoning":
            segments.append({"type": "reasoning", "content": _reasoning_text(match.group(2))})
        # code_interpreter / unknown → omitted for the model
    push_legacy_tools_from_text(content[pos:])
    return segments


def expand_assistant_content_to_messages(content: str) -> list[dict]:
    """Convert UI-serialized assistant content into OpenAI assistant/tool messages.

    ``<details type="tool_calls">`` (and legacy ``<tool_calls>`` XML) become
    native ``tool_calls`` + ``role: tool`` turns. code_interpreter chrome is
    dropped.

    Tool calls stored with a ``step`` mark are rebuilt as
    content_blocks_to_messages sent them while the turn ran: one assistant
    message per step, with the reasoning that came before it. Reasoning is
    dropped everywhere else.
    """
    if not isinstance(content, str):
        return []
    if not content.strip():
        return []

    needs_expand = (
        'type="tool_calls"' in content
        or 'type="reasoning"' in content
        or 'type="code_interpreter"' in content
        or "<tool_calls" in content
    )
    if not needs_expand:
        return [{"role": "assistant", "content": content}]

    segments = _segment_assistant_content(content)
    messages: list[dict] = []
    pending: list[dict] = []
    idx = 0

    def take_pending(reasoning: bool) -> str:
        nonlocal pending
        parts = [
            segment["content"].strip()
            for segment in pending
            if reasoning or segment["type"] == "text"
        ]
        pending = []
        return "\n".join(part for part in parts if part).strip()

    while idx < len(segments):
        segment = segments[idx]
        if segment["type"] != "tool_calls":
            pending.append(segment)
            idx += 1
            continue

        # Gather one step's tool calls into one assistant turn. Calls stored
        # before the step mark existed have none, so they all gather together.
        step = segment["attrs"].get("step")
        batch_attrs: list[dict] = []
        while (
            idx < len(segments)
            and segments[idx]["type"] == "tool_calls"
            and segments[idx]["attrs"].get("step") == step
        ):
            batch_attrs.append(segments[idx]["attrs"])
            idx += 1

        tool_calls = []
        tool_messages = []
        for attrs in batch_attrs:
            tool_id = attrs.get("id") or f"call_{uuid4().hex[:24]}"
            name = attrs.get("name") or "unknown"
            arguments = _tool_arguments_string(
                _decode_attr_value(attrs.get("arguments") or attrs.get("params"))
            )
            tool_calls.append(
                {
                    "id": tool_id,
                    "type": "function",
                    "function": {"name": name, "arguments": arguments},
                }
            )
            result_raw = attrs.get("result")
            if result_raw is not None and result_raw != "":
                decoded = _decode_attr_value(result_raw)
                tool_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_id,
                        "content": compact_tool_result_for_model(decoded),
                    }
                )
            else:
                tool_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_id,
                        "content": "",
                    }
                )

        messages.append(
            {
                "role": "assistant",
                "content": take_pending(reasoning=step is not None) or None,
                "tool_calls": tool_calls,
            }
        )
        messages.extend(tool_messages)

    text = take_pending(reasoning=False)
    if text:
        messages.append({"role": "assistant", "content": text})
    return messages


def expand_ui_tool_history_messages(messages: Optional[list[dict]]) -> list[dict]:
    """Expand UI ``<details type="tool_calls">`` history into native tool turns.

    Idempotent when messages are already OpenAI-native (assistant ``tool_calls``
    + ``role: tool``). Safe to run on every chat completion request.
    """
    out: list[dict] = []
    for message in messages or []:
        role = message.get("role")
        content = message.get("content")

        # Already-native tool turns pass through.
        if role == "tool" or message.get("tool_calls"):
            out.append(message)
            continue

        if role == "assistant" and isinstance(content, str):
            if (
                'type="tool_calls"' in content
                or 'type="reasoning"' in content
                or 'type="code_interpreter"' in content
                or "<tool_calls" in content
            ):
                expanded = expand_assistant_content_to_messages(content)
                if expanded:
                    out.extend(expanded)
                    continue

        out.append(message)
    return out
