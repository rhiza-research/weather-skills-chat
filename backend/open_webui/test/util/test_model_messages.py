"""Tests for model-facing message compaction and system-prompt idempotency."""

from __future__ import annotations

import html
import json
import re
import unittest
from datetime import datetime

from open_webui.utils.misc import add_or_update_system_message
from open_webui.utils.model_messages import (
    compact_tool_result_for_model,
    content_blocks_to_messages,
    expand_assistant_content_to_messages,
    expand_ui_tool_history_messages,
    serialize_content_blocks_for_model,
    strip_message_details_for_tasks,
    tool_result_for_chat,
)
from open_webui.routers.openai import (
    enable_prompt_caching,
    _is_anthropic_model,
)


class SystemMessageIdempotencyTest(unittest.TestCase):
    def test_repeated_apply_does_not_stack(self):
        system = "You are the weather agent."
        messages = [{"role": "user", "content": "hi"}]
        for _ in range(5):
            add_or_update_system_message(system, messages)
        self.assertEqual(messages[0]["role"], "system")
        self.assertEqual(messages[0]["content"].count(system), 1)

    def test_client_then_server_same_prompt_stays_once(self):
        system = "You are the weather agent."
        messages = [{"role": "system", "content": system}, {"role": "user", "content": "hi"}]
        add_or_update_system_message(system, messages)
        self.assertEqual(messages[0]["content"], system)

    def test_different_prefix_still_prepends_once(self):
        messages = [{"role": "system", "content": "client hint"}, {"role": "user", "content": "hi"}]
        add_or_update_system_message("model system", messages)
        self.assertEqual(messages[0]["content"], "model system\nclient hint")
        add_or_update_system_message("model system", messages)
        self.assertEqual(messages[0]["content"], "model system\nclient hint")


class CompactToolResultTest(unittest.TestCase):
    def test_success_drops_stderr_and_infra(self):
        payload = {
            "ok": True,
            "exit_code": 0,
            "script": "fetch.py",
            "argv": ["--out", "x.zarr"],
            "stdout": "wrote x.zarr",
            "stderr": "Downloading cpython...\nInstalled packages",
            "cwd": "/tmp/sandbox",
            "sandlock": True,
            "landlock_backend": "sandlock",
        }
        out = json.loads(compact_tool_result_for_model(json.dumps(payload, indent=2)))
        self.assertNotIn("stderr", out)
        self.assertNotIn("cwd", out)
        self.assertNotIn("sandlock", out)
        self.assertEqual(out["stdout"], "wrote x.zarr")
        self.assertTrue(out["ok"])

    def test_failure_keeps_stderr(self):
        payload = {
            "ok": False,
            "exit_code": 1,
            "stdout": "",
            "stderr": "Traceback: boom",
            "cwd": "/tmp",
            "sandlock": True,
        }
        out = json.loads(compact_tool_result_for_model(json.dumps(payload)))
        self.assertEqual(out["stderr"], "Traceback: boom")
        self.assertNotIn("cwd", out)

    def test_truncates_long_stdout(self):
        payload = {"ok": True, "exit_code": 0, "stdout": "x" * 50_000}
        out = json.loads(compact_tool_result_for_model(json.dumps(payload)))
        self.assertIn("truncated", out["stdout"])
        self.assertLess(len(out["stdout"]), 20_000)

    def test_drops_argv_on_success_and_failure(self):
        # The model's own tool call already holds the arguments; echoing them is re-sent on every later call.
        for ok, code in ((True, 0), (False, 2)):
            payload = {"ok": ok, "exit_code": code, "script": "plot.py", "argv": ["-i", "a.zarr", "--title", "x" * 500],
                       "stdout": "wrote a.png", "stderr": "usage error"}
            out = json.loads(compact_tool_result_for_model(json.dumps(payload)))
            self.assertNotIn("argv", out)
            self.assertEqual(out["stdout"], "wrote a.png")


class StripTaskHistoryTest(unittest.TestCase):
    def test_strips_tool_calls_and_reasoning(self):
        messages = [
            {"role": "user", "content": "Fetch Kenya precip"},
            {
                "role": "assistant",
                "content": (
                    '<details type="reasoning" done="true"><summary>Thinking</summary>'
                    "secret thoughts</details>\n"
                    '<details type="tool_calls" done="true" name="ecmwf_fetch" '
                    'result="{&quot;ok&quot;: true, &quot;stderr&quot;: &quot;uv noise&quot;}">'
                    "<summary>Tool</summary></details>\n\nHere is the forecast."
                ),
            },
        ]
        cleaned = strip_message_details_for_tasks(messages)
        self.assertEqual(cleaned[0]["content"], "Fetch Kenya precip")
        self.assertEqual(cleaned[1]["content"], "Here is the forecast.")
        self.assertNotIn("tool_calls", cleaned[1]["content"])
        self.assertNotIn("uv noise", cleaned[1]["content"])
        # Original unchanged
        self.assertIn("tool_calls", messages[1]["content"])


class SerializeForModelTest(unittest.TestCase):
    def test_no_details_html(self):
        blocks = [
            {"type": "reasoning", "content": "I will call a tool"},
            {"type": "text", "content": "Done."},
        ]
        text = serialize_content_blocks_for_model(blocks)
        self.assertEqual(text, "I will call a tool\nDone.")
        self.assertNotIn("<details", text)


class ExpandUiToolHistoryTest(unittest.TestCase):
    def test_expands_details_into_native_tool_turns(self):
        content = (
            '<details type="reasoning" done="true"><summary>Thought</summary>'
            "secret</details>\n"
            "I will fetch Kenya precip.\n"
            '<details type="tool_calls" done="true" '
            'id="call_abc" name="create_folder" '
            'arguments="{&quot;path&quot;: &quot;kenya&quot;}" '
            'result="&quot;Created folder: `kenya`.&quot;">'
            "<summary>Tool Executed</summary></details>\n\n"
            "Done with the map."
        )
        expanded = expand_assistant_content_to_messages(content)
        self.assertEqual(expanded[0]["role"], "assistant")
        self.assertEqual(expanded[0]["content"], "I will fetch Kenya precip.")
        self.assertEqual(len(expanded[0]["tool_calls"]), 1)
        tc = expanded[0]["tool_calls"][0]
        self.assertEqual(tc["id"], "call_abc")
        self.assertEqual(tc["function"]["name"], "create_folder")
        self.assertEqual(json.loads(tc["function"]["arguments"])["path"], "kenya")
        self.assertEqual(expanded[1]["role"], "tool")
        self.assertEqual(expanded[1]["tool_call_id"], "call_abc")
        self.assertIn("Created folder", expanded[1]["content"])
        self.assertEqual(expanded[2]["role"], "assistant")
        self.assertEqual(expanded[2]["content"], "Done with the map.")
        self.assertNotIn("secret", json.dumps(expanded))
        self.assertNotIn("<details", json.dumps(expanded))

    def test_groups_consecutive_tool_calls(self):
        content = (
            '<details type="tool_calls" done="true" id="c1" name="a" '
            'arguments="{}" result="&quot;1&quot;">'
            "<summary>Tool</summary></details>\n"
            '<details type="tool_calls" done="true" id="c2" name="b" '
            'arguments="{}" result="&quot;2&quot;">'
            "<summary>Tool</summary></details>"
        )
        expanded = expand_assistant_content_to_messages(content)
        self.assertEqual(len(expanded), 3)  # 1 assistant + 2 tools
        self.assertEqual(len(expanded[0]["tool_calls"]), 2)
        self.assertEqual(expanded[1]["tool_call_id"], "c1")
        self.assertEqual(expanded[2]["tool_call_id"], "c2")

    def test_expands_legacy_xml_tool_markup(self):
        content = (
            "Working on it.\n"
            '<tool_calls name="create_folder" result="&quot;Created folder: `x`.&quot;"/>\n'
            '<tool_calls name="dynamical_fetch" result="{&quot;ok&quot;: true, &quot;exit_code&quot;: 0, &quot;stdout&quot;: &quot;hi&quot;}"/>'
        )
        expanded = expand_assistant_content_to_messages(content)
        self.assertEqual(expanded[0]["role"], "assistant")
        self.assertEqual(len(expanded[0]["tool_calls"]), 2)
        self.assertEqual(expanded[0]["tool_calls"][0]["function"]["name"], "create_folder")
        self.assertEqual(expanded[1]["role"], "tool")
        self.assertTrue(expanded[2]["content"])  # compacted skill JSON

    def test_history_list_idempotent_for_native_messages(self):
        native = [
            {"role": "user", "content": "hi"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "a", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "c1", "content": "ok"},
        ]
        self.assertEqual(expand_ui_tool_history_messages(native), native)

    def test_history_list_expands_assistant_ui_content(self):
        messages = [
            {"role": "user", "content": "forecast Kenya"},
            {
                "role": "assistant",
                "content": (
                    '<details type="tool_calls" done="true" id="c1" name="resolve_region" '
                    'arguments="{&quot;argv&quot;: [&quot;KEN&quot;]}" '
                    'result="{&quot;ok&quot;: true, &quot;exit_code&quot;: 0, &quot;stdout&quot;: &quot;bbox&quot;}">'
                    "<summary>Tool</summary></details>\n\nHere is the forecast."
                ),
            },
            {"role": "user", "content": "now IFS ENS"},
        ]
        out = expand_ui_tool_history_messages(messages)
        self.assertEqual(out[0]["role"], "user")
        self.assertEqual(out[1]["role"], "assistant")
        self.assertIn("tool_calls", out[1])
        self.assertEqual(out[2]["role"], "tool")
        self.assertEqual(out[3]["role"], "assistant")
        self.assertEqual(out[3]["content"], "Here is the forecast.")
        self.assertEqual(out[4]["role"], "user")
        self.assertEqual(out[4]["content"], "now IFS ENS")


def _stored(content_blocks: list[dict]) -> str:
    """Content blocks as the chat stores them: what middleware's
    serialize_content_blocks writes for text, reasoning and finished tool calls."""
    out = ""
    for index, block in enumerate(content_blocks):
        if block["type"] == "text":
            out += f"{block['content'].strip()}\n"
        elif block["type"] == "reasoning":
            quoted = "\n".join(f"> {line}" for line in block["content"].splitlines())
            out += (
                f'\n<details type="reasoning" done="true" duration="3">\n'
                f"<summary>Thought for 3 seconds</summary>\n{quoted}\n</details>\n"
            )
        else:
            shown = ""
            for call, result in zip(block["content"], block["results"]):
                shown += (
                    f'\n<details type="tool_calls" done="true" id="{call["id"]}" '
                    f'name="{call["function"]["name"]}" '
                    f'arguments="{html.escape(json.dumps(call["function"]["arguments"]))}" '
                    f'result="{html.escape(json.dumps(result["content"]))}" files="" '
                    f'duration="2" step="{index}">\n<summary>Tool Executed</summary>\n</details>\n'
                )
            out += f"\n{shown}\n\n"
    return out.strip()


def _step(*names: str) -> dict:
    calls = [
        {"id": f"toolu_{name}", "type": "function", "function": {"name": name, "arguments": '{"a": 1}'}}
        for name in names
    ]
    results = [{"tool_call_id": call["id"], "content": f"{call['id']} done"} for call in calls]
    return {"type": "tool_calls", "content": calls, "results": results}


class TurnReplayTest(unittest.TestCase):
    """A finished turn is rebuilt from the stored chat exactly as it was sent
    while it ran, so the next message reads the provider's prompt cache."""

    BLOCKS = [
        {"type": "reasoning", "content": "I need the region first.\nThen the rainfall."},
        {"type": "text", "content": "Fetching both."},
        _step("resolve_region", "chirps_fetch"),
        {"type": "text", "content": ""},
        _step("clip_region"),
        {"type": "text", "content": ""},
        {"type": "reasoning", "content": "Now the map."},
        _step("plot"),
        {"type": "text", "content": ""},
    ]

    def test_the_rebuilt_turn_starts_with_what_was_sent_while_it_ran(self):
        sent = content_blocks_to_messages(self.BLOCKS)
        answer = [
            {"type": "reasoning", "content": "Done."},
            {"type": "text", "content": "Here is the map."},
        ]
        rebuilt = expand_assistant_content_to_messages(_stored(self.BLOCKS + answer))
        self.assertEqual(rebuilt[: len(sent)], sent)
        # One assistant message per step, each with its reasoning and text.
        self.assertEqual([len(m["tool_calls"]) for m in sent if m.get("tool_calls")], [2, 1, 1])
        self.assertEqual(sent[0]["content"], "I need the region first.\nThen the rainfall.\nFetching both.")
        # The answer after the last step keeps only its text, as before.
        self.assertEqual(rebuilt[len(sent) :], [{"role": "assistant", "content": "Here is the map."}])

    def test_a_turn_stored_without_step_marks_is_rebuilt_without_its_reasoning(self):
        old = re.sub(r' step="\d+"', "", _stored(self.BLOCKS))
        calls = [m for m in expand_assistant_content_to_messages(old) if m.get("tool_calls")]
        # Adjacent tool calls gather into one message, whatever step they were.
        self.assertEqual([len(m["tool_calls"]) for m in calls], [3, 1])
        self.assertEqual([m["content"] for m in calls], ["Fetching both.", None])


class OpenRouterCacheTest(unittest.TestCase):
    def test_anthropic_detection(self):
        self.assertTrue(_is_anthropic_model("anthropic/claude-sonnet-4"))
        self.assertFalse(_is_anthropic_model("openai/gpt-4o"))

    def test_injects_cache_control_session_and_breakpoints(self):
        payload = {
            "model": "anthropic/claude-sonnet-4",
            "messages": [
                {"role": "system", "content": "You are helpful."},
                {"role": "user", "content": "hi"},
            ],
            "tools": [
                {"type": "function", "function": {"name": "a", "parameters": {}}},
                {"type": "function", "function": {"name": "b", "parameters": {}}},
            ],
        }
        original_tools = payload["tools"]
        out = enable_prompt_caching(
            "https://openrouter.ai/api/v1",
            payload,
            {"chat_id": "abc-123", "user_id": "user-1"},
        )
        self.assertEqual(out["cache_control"], {"type": "ephemeral"})
        self.assertEqual(out["session_id"], "abc-123")
        self.assertTrue(out["prompt_cache_key"].startswith("user-1:"))
        # System becomes multipart with cache_control
        sys_content = out["messages"][0]["content"]
        self.assertIsInstance(sys_content, list)
        self.assertEqual(sys_content[0]["text"], "You are helpful.")
        self.assertEqual(sys_content[0]["cache_control"], {"type": "ephemeral"})
        # Last tool marked; shared list not mutated
        self.assertEqual(out["tools"][-1]["cache_control"], {"type": "ephemeral"})
        self.assertNotIn("cache_control", original_tools[-1])
        self.assertNotIn("cache_control", out["tools"][0])

    def test_other_connections_get_only_the_cache_markers(self):
        payload = {"model": "anthropic/claude-sonnet-4", "messages": []}
        out = enable_prompt_caching(
            "https://router.example.com/v1",
            payload,
            {"chat_id": "abc-123", "user_id": "user-1"},
        )
        self.assertEqual(out["cache_control"], {"type": "ephemeral"})
        self.assertNotIn("session_id", out)
        self.assertNotIn("prompt_cache_key", out)

    def test_openai_sticky_prompt_cache_key_from_user(self):
        payload = {
            "model": "openai/gpt-4o",
            "messages": [{"role": "system", "content": "sys"}],
            "tools": [{"type": "function", "function": {"name": "a"}}],
        }
        user = type("U", (), {"id": "user-42"})()
        out = enable_prompt_caching(
            "https://openrouter.ai/api/v1",
            payload,
            {"chat_id": "chat-A"},
            user,
        )
        self.assertNotIn("cache_control", out)
        self.assertEqual(out["session_id"], "chat-A")
        self.assertEqual(
            out["prompt_cache_key"],
            f"user-42:{datetime.now().strftime('%Y-%m-%d')}",
        )
        # Same user, different chat → same cache key
        out2 = enable_prompt_caching(
            "https://openrouter.ai/api/v1",
            {
                "model": "openai/gpt-4o",
                "messages": [{"role": "system", "content": "sys"}],
            },
            {"chat_id": "chat-B"},
            user,
        )
        self.assertEqual(out["prompt_cache_key"], out2["prompt_cache_key"])
        self.assertNotEqual(out["session_id"], out2["session_id"])


class ToolResultForChatTest(unittest.TestCase):
    def test_small_results_are_serialized_unchanged(self):
        skill = {"ok": True, "exit_code": 0, "stdout": "done", "stderr": "", "argv": ["-i", "a.zarr"]}
        self.assertEqual(tool_result_for_chat(skill), json.dumps(skill, indent=2))
        self.assertEqual(tool_result_for_chat([{"a": 1}]), json.dumps([{"a": 1}], indent=2))
        self.assertEqual(tool_result_for_chat("plain"), "plain")
        self.assertIsNone(tool_result_for_chat(None))

    def test_huge_skill_stdout_is_cut_and_the_rest_kept(self):
        skill = {
            "ok": False,
            "exit_code": 1,
            "stdout": "x" * 5_000_000,
            "stderr": "Traceback: boom",
            "argv": ["--max-values", "0"],
        }
        saved = json.loads(tool_result_for_chat(skill))
        self.assertLess(len(saved["stdout"]), 26_000)
        self.assertIn("truncated 4975000 chars", saved["stdout"])
        self.assertEqual(saved["stderr"], "Traceback: boom")
        self.assertEqual(saved["exit_code"], 1)
        self.assertEqual(saved["argv"], ["--max-values", "0"])

    def test_other_huge_results_are_cut(self):
        self.assertLess(len(tool_result_for_chat("y" * 5_000_000)), 51_000)
        self.assertLess(len(tool_result_for_chat(["z" * 100] * 50_000)), 51_000)
        self.assertLess(len(tool_result_for_chat({"rows": ["z" * 100] * 50_000})), 51_000)


if __name__ == "__main__":
    unittest.main()
