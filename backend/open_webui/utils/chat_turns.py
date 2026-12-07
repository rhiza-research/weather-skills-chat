"""Append one client-minted turn and rebuild the model transcript from storage."""

import logging
import re
from typing import Optional

from fastapi import HTTPException, status

from open_webui.env import SRC_LOG_LEVELS
from open_webui.models.chats import Chats
from open_webui.utils.misc import get_message_list
from open_webui.utils.organizations import can_write_chat

log = logging.getLogger(__name__)
log.setLevel(SRC_LOG_LEVELS["MAIN"])

_HIDDEN_DETAILS = re.compile(
    r'<details\s+type="(?:reasoning|code_interpreter)"[^>]*>.*?</details>',
    re.IGNORECASE | re.DOTALL,
)

_UPLOAD_NOTE_LINE = re.compile(
    r"The user uploaded an? (?:image|file) at `[^`]+`\."
)


def artifact_upload_note(files) -> str:
    """Path lines for the model; not stored in visible message text."""
    lines = []
    for item in files or []:
        if not isinstance(item, dict):
            continue
        loc = item.get("sandboxPath") or item.get("sandbox_path") or item.get("name")
        if not loc:
            continue
        awaiting = item.get("awaitingApproval") or item.get("awaiting_approval")
        if not (awaiting or item.get("sandboxPath") or item.get("sandbox_path")):
            continue
        kind = "an image" if item.get("type") == "image" else "a file"
        lines.append(f"The user uploaded {kind} at `{loc}`.")
    return "\n".join(lines)


def with_artifact_upload_note(content, files):
    return _append_note(content, artifact_upload_note(files), _UPLOAD_NOTE_LINE)


def _append_note(content, note, already=None):
    """Add note after the text of a message; skip when ``already`` matches it."""
    if not note:
        return content
    if isinstance(content, str):
        if already and already.search(content):
            return content
        if content.strip():
            return f"{content}\n\n{note}"
        return note
    if isinstance(content, list):
        parts = []
        added = False
        for part in content:
            if (
                not added
                and isinstance(part, dict)
                and part.get("type") == "text"
            ):
                text = part.get("text") or ""
                if already and already.search(text):
                    return content
                extra = f"{text}\n\n{note}" if text.strip() else note
                parts.append({**part, "text": extra})
                added = True
            else:
                parts.append(part)
        if not added:
            return [{"type": "text", "text": note}, *content]
        return parts
    return content


def compaction_note(summary: str) -> str:
    return (
        "Earlier messages in this conversation were compacted. Their summary:\n\n"
        f"{summary}"
    )


def prepend_note(content, note):
    """Put note before the text of a message."""
    if not note:
        return content
    if isinstance(content, list):
        return [{"type": "text", "text": note}, *content]
    if isinstance(content, str) and content.strip():
        return f"{note}\n\n{content}"
    return note


# On a stored user message: the tool runner size the chat was switched to when
# the message was sent (skill_k8s_sandbox.chosen_size_line). Absent on the
# starting size.
RUNNER_SIZE_KEY = "toolRunner"


def runner_size_note(previous: Optional[str], current: Optional[str]) -> str:
    """What a user message tells the model when the chat's tool runner size is
    not the one the user message before it had."""
    if current == previous:
        return ""
    if current:
        return f"Now using the {current} tool runner."
    return "Now using the tool runner size this chat started on again."


def compacted_at(message) -> Optional[str]:
    """The summary when a compaction finished at this message, else None."""
    compaction = message.get("compaction") if isinstance(message, dict) else None
    if isinstance(compaction, dict) and compaction.get("status") == "done":
        return compaction.get("summary") or None
    return None


class ChatRevisionConflict(Exception):
    def __init__(self, revision: int):
        super().__init__("Chat was updated")
        self.revision = revision


def messages_for_model(chat: dict, message_id: str) -> list[dict]:
    """Linearize a stored chat the way the client used to, minus hidden details.

    The chat's ``chatNotes`` go after the first user message on every turn,
    so the transcript prefix never changes. A user message sent after the
    chat's tool runner size changed says so, on every turn. Messages up to the latest
    compaction are left out; its summary goes before the first user message
    after it.
    """
    chat = chat or {}
    notes = "\n\n".join(note for note in chat.get("chatNotes") or [] if note)
    bag = (chat.get("history") or {}).get("messages") or {}
    chain = get_message_list(bag, message_id) or []
    summary = None
    for index in range(len(chain) - 1, -1, -1):
        summary = compacted_at(chain[index])
        if summary:
            chain = chain[index + 1 :]
            break
    prepared = []
    runner_size = None
    for message in chain:
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        merged = message.get("merged") if isinstance(message.get("merged"), dict) else {}
        content = merged.get("content")
        if content is None:
            content = message.get("content")
        if isinstance(content, str):
            content = _HIDDEN_DETAILS.sub("", content)
        if role == "user":
            content = with_artifact_upload_note(content, message.get("files"))
            size = message.get(RUNNER_SIZE_KEY) or None
            content = _append_note(content, runner_size_note(runner_size, size))
            runner_size = size
            content = _append_note(content, notes)
            notes = ""  # first user message only
            if summary:
                content = prepend_note(content, compaction_note(summary))
                summary = None
        item = {"role": role, "content": content}
        if message.get("tool_calls"):
            item["tool_calls"] = message["tool_calls"]
        if message.get("tool_call_id"):
            item["tool_call_id"] = message["tool_call_id"]
        files = message.get("files") or []
        images = [
            file
            for file in files
            if isinstance(file, dict)
            and file.get("type") == "image"
            and role == "user"
            and not (file.get("awaiting_approval") or file.get("awaitingApproval"))
        ]
        if images and isinstance(content, str):
            item["content"] = [
                {"type": "text", "text": content},
                *[
                    {"type": "image_url", "image_url": {"url": file.get("url")}}
                    for file in images
                    if file.get("url")
                ],
            ]
        if role in ("user", "system", "tool"):
            prepared.append(item)
            continue
        if item.get("tool_calls"):
            prepared.append(item)
            continue
        body = item.get("content")
        if isinstance(body, str) and body.strip():
            prepared.append(item)
        elif isinstance(body, list) and body:
            prepared.append(item)
    return prepared


def _expected_revision(turn: dict) -> Optional[int]:
    if turn.get("expected_revision") is None:
        return None
    try:
        return int(turn["expected_revision"])
    except (TypeError, ValueError):
        return None


def store_refused_turn(chat_id: str, turn, user, error: str) -> bool:
    """Store a turn refused before it ran, its reply finished with the error.

    Without this the chat ends on the user message with no reply, and the
    error the user saw is gone on reload. Best effort: the refusal is still
    returned when this cannot write.
    """
    if not isinstance(turn, dict):
        return False
    user_message = turn.get("user_message")
    assistant_message = turn.get("assistant_message")
    if not isinstance(user_message, dict) or not user_message.get("id"):
        return False
    if not isinstance(assistant_message, dict) or not assistant_message.get("id"):
        return False
    try:
        chat = Chats.get_chat_access_row(chat_id)
        if chat is None or not can_write_chat(user, chat):
            return False
        _, state = Chats.append_turn(
            chat_id,
            user_message,
            {**assistant_message, "done": True, "error": {"content": error}},
            _expected_revision(turn),
        )
    except Exception:
        log.warning("Could not store refused turn chat_id=%s", chat_id, exc_info=True)
        return False
    return state == "ok"


def prepare_completion_messages(
    chat_id: str, turn: dict, user
) -> tuple[list[dict], Optional[dict]]:
    """Store the new user and assistant messages, then build the model transcript.

    Also returns the saved reply the new user message follows, if any.

    A mismatched ``expected_revision`` does not write. The caller turns that
    into a conflict the client refetches.
    """
    if not isinstance(turn, dict):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="Invalid turn")
    user_message = turn.get("user_message")
    assistant_message = turn.get("assistant_message")
    if not isinstance(user_message, dict) or not user_message.get("id"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="Missing user message")
    if not isinstance(assistant_message, dict) or not assistant_message.get("id"):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, detail="Missing assistant message"
        )

    chat = Chats.get_chat_access_row(chat_id)
    if chat is None or not can_write_chat(user, chat):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Access prohibited")

    from open_webui.utils.skill_k8s_sandbox import chosen_size_line

    # Ours to set, never the client's. Kept with the message so the transcript
    # says the same thing on every later turn.
    user_message = {k: v for k, v in user_message.items() if k != RUNNER_SIZE_KEY}
    size = chosen_size_line(chat_id)
    if size:
        user_message[RUNNER_SIZE_KEY] = size

    try:
        stored, state = Chats.append_turn(
            chat_id,
            user_message,
            assistant_message,
            _expected_revision(turn),
        )
    except Exception as exc:
        from open_webui.models.chats import ChatWriteError

        if isinstance(exc, ChatWriteError):
            raise HTTPException(
                status.HTTP_409_CONFLICT if exc.busy else status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=str(exc),
            ) from exc
        raise
    if state == "conflict":
        from open_webui.utils.chat_realtime import chat_revision, schedule_chat_committed

        schedule_chat_committed(chat_id)
        raise ChatRevisionConflict(chat_revision(stored) if stored else 0)
    if state == "invalid":
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail="The parent message for this turn is missing.",
        )
    if state == "error" or stored is None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail="The chat could not be saved. Please try again.",
        )

    saved = (stored.chat.get("history") or {}).get("messages") or {}
    parent = saved.get(user_message.get("parentId"))
    if not (isinstance(parent, dict) and parent.get("role") == "assistant"):
        parent = None
    return messages_for_model(stored.chat, assistant_message["id"]), parent
