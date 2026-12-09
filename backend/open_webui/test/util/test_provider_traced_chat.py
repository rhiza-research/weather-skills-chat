"""Model calls through utils.chat (the title/tag task path) to the OpenAI router."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from open_webui.constants import TASKS
from open_webui.routers import openai as openai_router
from open_webui.utils import chat
from open_webui.utils import langfuse_tracing as lf


class _FakeResponse:
    status = 200
    headers = {"Content-Type": "application/json"}

    async def json(self):
        return {"choices": [{"message": {"content": "Rain outlook"}}]}

    def raise_for_status(self):
        pass

    def close(self):
        pass


class _FakeSession:
    def __init__(self, sent):
        self.sent = sent

    async def request(self, **kwargs):
        self.sent.append(json.loads(kwargs["data"]))
        return _FakeResponse()

    async def close(self):
        pass


def _request(style):
    config = SimpleNamespace(
        OPENAI_API_BASE_URLS=["https://openrouter.ai/api/v1"],
        OPENAI_API_KEYS=["key"],
        OPENAI_API_CONFIGS={"0": {"model_call_tracing": style}},
    )
    models = {"openai/gpt-4o": {"id": "openai/gpt-4o", "owned_by": "openai"}}
    return SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(config=config, MODELS=models)),
        state=SimpleNamespace(),
        headers={},
    )


class TitleCallThroughChatTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        lf._trace_var.set(None)
        lf._trace_metadata_var.set(None)
        lf._generation_stack_var.set(None)
        self.root = MagicMock(trace_id="c" * 32, id="d" * 16)
        lf._trace_var.set(self.root)
        lf._trace_metadata_var.set(
            {"chat_id": "chat-1", "message_id": "msg-1", "model": "weather-agent"}
        )
        self.user = SimpleNamespace(
            id="uid-99", email="bob@example.com", name="Bob", role="admin"
        )
        self.sent = []
        self.patches = [
            patch.object(lf, "tracing_enabled", return_value=True),
            patch.object(chat, "tracing_enabled", return_value=True),
            patch.object(openai_router, "tracing_enabled", return_value=True),
            patch.object(openai_router.Models, "get_model_by_id", return_value=None),
            patch.object(
                openai_router.aiohttp,
                "ClientSession",
                side_effect=lambda **kwargs: _FakeSession(self.sent),
            ),
            patch.object(chat, "enforce_usage_caps"),
            patch.object(chat, "resolve_usage_context"),
            patch.object(chat, "bind_usage_to_response", side_effect=lambda r, c: r),
        ]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()
        lf._trace_var.set(None)
        lf._trace_metadata_var.set(None)
        lf._generation_stack_var.set(None)

    def _title_form(self):
        return {
            "model": "openai/gpt-4o",
            "messages": [{"role": "user", "content": "Generate a title"}],
            "stream": False,
            "metadata": {"task": "title_generation", "chat_id": "chat-1"},
        }

    async def test_openrouter_title_call_nests_under_root_span(self):
        response = await chat.generate_chat_completion(
            _request("openrouter"), self._title_form(), self.user
        )

        self.assertEqual(response["choices"][0]["message"]["content"], "Rain outlook")
        self.root.start_observation.assert_not_called()
        body = self.sent[0]
        self.assertEqual(body["trace"]["trace_id"], "c" * 32)
        self.assertEqual(body["trace"]["parent_span_id"], "d" * 16)
        self.assertEqual(body["trace"]["generation_name"], "title_generation")
        self.assertEqual(
            json.loads(body["trace"]["prompt_parts"]),
            [["conversation", None, len("Generate a title")]],
        )
        self.assertEqual(body["user"], "bob@example.com")
        self.assertEqual(body["session_id"], "chat-1")
        self.assertNotIn("metadata", body)

    async def test_style_decision_error_records_app_generation_only(self):
        with patch.object(
            chat,
            "model_call_tracing_style_for_model",
            side_effect=RuntimeError("config read failed"),
        ):
            await chat.generate_chat_completion(
                _request("openrouter"), self._title_form(), self.user
            )

        self.assertEqual(
            self.root.start_observation.call_args.kwargs["as_type"], "generation"
        )
        body = self.sent[0]
        for key in ("trace", "user"):
            self.assertNotIn(key, body)

    async def test_stale_style_in_reused_metadata_is_dropped(self):
        form = self._title_form()
        form["metadata"]["model_call_tracing"] = "openrouter"
        await chat.generate_chat_completion(_request("app"), form, self.user)

        self.assertEqual(
            self.root.start_observation.call_args.kwargs["as_type"], "generation"
        )
        self.assertNotIn("trace", self.sent[0])


    async def test_shared_state_metadata_never_gains_style(self):
        request = _request("openrouter")
        shared = {"task": "title_generation", "chat_id": "chat-1"}
        request.state.metadata = shared
        form = self._title_form()
        form["metadata"] = shared

        await chat.generate_chat_completion(request, form, self.user)
        self.assertNotIn("model_call_tracing", shared)
        self.assertIn("trace", self.sent[0])
        self.root.start_observation.assert_not_called()

        request.app.state.config.OPENAI_API_CONFIGS = {"0": {}}
        await chat.generate_chat_completion(request, form, self.user)
        self.assertNotIn("model_call_tracing", shared)
        self.assertEqual(
            self.root.start_observation.call_args.kwargs["as_type"], "generation"
        )
        for key in ("trace", "user"):
            self.assertNotIn(key, self.sent[1])

        # A task that copies request.state.metadata into a fresh form.
        await chat.generate_chat_completion(
            request, {**self._title_form(), "metadata": dict(shared)}, self.user
        )
        self.assertNotIn("model_call_tracing", shared)
        for key in ("trace", "user"):
            self.assertNotIn(key, self.sent[2])


class RouterProviderFieldsTest(unittest.IsolatedAsyncioTestCase):
    """The router adds provider fields only when the carried style and the
    serving connection's configured style are the same provider style."""

    async def asyncSetUp(self):
        lf._trace_var.set(MagicMock(trace_id="c" * 32, id="d" * 16))
        lf._trace_metadata_var.set({"chat_id": "chat-1"})
        self.user = SimpleNamespace(
            id="uid-99", email="bob@example.com", name="Bob", role="admin"
        )
        self.sent = []
        self.patches = [
            patch.object(lf, "tracing_enabled", return_value=True),
            patch.object(openai_router.Models, "get_model_by_id", return_value=None),
            patch.object(
                openai_router.aiohttp,
                "ClientSession",
                side_effect=lambda **kwargs: _FakeSession(self.sent),
            ),
        ]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in reversed(self.patches):
            p.stop()
        lf._trace_var.set(None)
        lf._trace_metadata_var.set(None)

    async def _send(self, connection_style, carried_style, top_level=False):
        form = {
            "model": "openai/gpt-4o",
            "messages": [{"role": "user", "content": "hi"}],
            "metadata": {"chat_id": "chat-1", "model_call_tracing": carried_style},
        }
        if top_level:
            form["model_call_tracing"] = carried_style
        await openai_router.generate_chat_completion(
            _request(connection_style), form, user=self.user
        )
        body = self.sent[-1]
        self.assertNotIn("model_call_tracing", body)
        self.assertNotIn("metadata", body)
        return body

    async def test_direct_call_injected_style_on_app_connection_adds_nothing(self):
        body = await self._send("app", "openrouter", top_level=True)
        for key in ("trace", "user"):
            self.assertNotIn(key, body)

    async def test_carried_openrouter_on_app_connection_adds_nothing(self):
        body = await self._send("app", "openrouter")
        for key in ("trace", "user"):
            self.assertNotIn(key, body)

    async def test_carried_app_on_openrouter_connection_adds_nothing(self):
        body = await self._send("openrouter", "app")
        for key in ("trace", "user"):
            self.assertNotIn(key, body)

    async def test_both_openrouter_adds_fields(self):
        body = await self._send("openrouter", "openrouter")
        self.assertEqual(body["trace"]["trace_id"], "c" * 32)
        self.assertEqual(body["trace"]["parent_span_id"], "d" * 16)
        self.assertEqual(body["trace"]["generation_name"], "llm")
        self.assertEqual(body["user"], "bob@example.com")


def _tool(name, description="d"):
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": {}},
    }


class PromptPartsTest(unittest.TestCase):
    """trace.prompt_parts: characters per part of the request, in send order."""

    def test_parts_in_send_order_with_tool_names(self):
        tools = [_tool("plot"), _tool("fetch")]
        call = {
            "id": "call-1",
            "type": "function",
            "function": {"name": "fetch", "arguments": "{}"},
        }
        payload = {
            "messages": [
                {
                    "role": "system",
                    "content": [{"type": "text", "text": "sys", "cache_control": {}}],
                },
                {"role": "developer", "content": "rules"},
                {"role": "user", "content": "hello"},
                {"role": "assistant", "content": "", "tool_calls": [call]},
                {"role": "tool", "tool_call_id": "call-1", "content": "result"},
                {"role": "assistant", "content": "done"},
                {"role": "function", "name": "plot", "content": "png"},
            ],
            "tools": tools,
        }

        self.assertEqual(
            lf.prompt_parts(payload),
            [
                ["tool_definitions", "plot", len(json.dumps(tools[0]))],
                ["tool_definitions", "fetch", len(json.dumps(tools[1]))],
                ["system", None, 3 + 5],
                ["conversation", None, 5 + len(json.dumps([call]))],
                ["tool_results", "fetch", 6],
                ["conversation", None, 4],
                ["tool_results", "plot", 3],
            ],
        )

    def test_tool_definition_inside_a_message_is_a_tool_definition(self):
        loaded = _tool("regrid")
        payload = {
            "messages": [
                {"role": "user", "content": "hi"},
                {"role": "user", "content": [loaded, {"type": "text", "text": "ok"}]},
                {"role": "tool", "tool_call_id": "x", "content": json.dumps([loaded])},
            ]
        }

        self.assertEqual(
            lf.prompt_parts(payload),
            [
                ["conversation", None, 2],
                ["tool_definitions", "regrid", len(json.dumps(loaded))],
                ["conversation", None, 2],
                ["tool_definitions", "regrid", len(json.dumps(loaded))],
            ],
        )

    def test_json_text_that_is_not_a_tool_definition_stays_in_its_part(self):
        call = {"type": "function", "function": {"name": "f", "arguments": "{}"}}
        mixed = json.dumps([_tool("x"), {"a": 1}])
        payload = {
            "messages": [
                {"role": "function", "name": "fetch", "content": '{"rows": 3}'},
                {"role": "user", "content": mixed},
                {"role": "user", "content": json.dumps(call)},
            ]
        }

        self.assertEqual(
            lf.prompt_parts(payload),
            [
                ["tool_results", "fetch", len('{"rows": 3}')],
                ["conversation", None, len(mixed) + len(json.dumps(call))],
            ],
        )

    def test_structures_count_non_ascii_characters_once(self):
        tool = _tool("plot", "précipitations")

        self.assertEqual(
            lf.prompt_parts({"tools": [tool]}),
            [["tool_definitions", "plot", len(json.dumps(tool, ensure_ascii=False))]],
        )

    def test_tool_name_that_is_not_a_plain_name_is_sent_as_other(self):
        spaced, long = _tool("has space"), _tool("x" * 65)
        payload = {
            "tools": [spaced],
            "messages": [
                {"role": "user", "content": json.dumps(long)},
                {"role": "function", "name": "what I typed", "content": "r"},
                {"role": "tool", "tool_call_id": "unknown", "content": "r2"},
            ],
        }

        self.assertEqual(
            lf.prompt_parts(payload),
            [
                [
                    "tool_definitions",
                    "other",
                    len(json.dumps(spaced)) + len(json.dumps(long)),
                ],
                ["tool_results", "other", 1],
                ["tool_results", None, 2],
            ],
        )

    def test_plain_tool_names_are_kept(self):
        tools = [_tool("ecmwf_fetch-2.v1:x"), _tool("x" * 64)]

        self.assertEqual(
            lf.prompt_parts({"tools": tools}),
            [
                ["tool_definitions", "ecmwf_fetch-2.v1:x", len(json.dumps(tools[0]))],
                ["tool_definitions", "x" * 64, len(json.dumps(tools[1]))],
            ],
        )

    def test_tools_and_ids_of_the_wrong_type_name_nothing(self):
        call = {"id": 7, "function": {"name": "plot"}}
        payload = {
            "tools": {"a": 1},
            "messages": [
                {"role": "assistant", "content": "", "tool_calls": [call]},
                {"role": "tool", "tool_call_id": 7, "content": "r"},
                {"role": "tool", "tool_call_id": ["x"], "content": "r2"},
                {"role": "function", "name": "", "content": "r3"},
                {"role": "assistant", "content": "hi", "tool_calls": {"a": 1}},
            ],
        }

        self.assertEqual(
            lf.prompt_parts(payload),
            [
                ["conversation", None, len(json.dumps([call]))],
                ["tool_results", None, 1 + 2 + 2],
                ["conversation", None, 2],
            ],
        )

    def test_tool_or_tool_call_that_is_not_a_dict_is_skipped(self):
        tool_calls = ["bad", {"id": "c", "function": "bad"}]
        payload = {
            "tools": ["bad", _tool("plot")],
            "messages": [
                {"role": "assistant", "content": "hi", "tool_calls": tool_calls},
            ],
        }

        self.assertEqual(
            lf.prompt_parts(payload),
            [
                ["tool_definitions", "plot", len(json.dumps(_tool("plot")))],
                ["conversation", None, 2 + len(json.dumps(tool_calls))],
            ],
        )

    def test_enum_task_names_the_generation_by_its_value(self):
        self.assertEqual(
            lf._generation_name({"task": TASKS.TITLE_GENERATION}), "title_generation"
        )

    def test_resent_request_counts_the_added_messages(self):
        sent = {
            "model": "anthropic/claude-opus-5.5",
            "messages": [
                {"role": "system", "content": "sys"},
                {"role": "user", "content": "hello"},
            ],
            "trace": {
                "generation_name": "llm",
                "prompt_parts": '[["system",null,3],["conversation",null,5]]',
            },
        }
        call = openai_router.ProviderCall(
            "https://openrouter.ai/api/v1", "key", json.dumps(sent), "chat-1", 0, None
        )

        body = json.loads(
            openai_router.resent_payload(
                call,
                100,
                "chat-compaction",
                [{"role": "user", "content": "Summarize"}],
            )
        )

        self.assertEqual(body["trace"]["generation_name"], "chat-compaction")
        self.assertEqual(
            json.loads(body["trace"]["prompt_parts"]),
            [["system", None, 3], ["conversation", None, 5 + len("Summarize")]],
        )

    def test_failed_count_drops_only_prompt_parts(self):
        payload = {"messages": [{"role": "user", "content": "x"}]}
        sent = {
            **payload,
            "trace": {"generation_name": "llm", "prompt_parts": "[]"},
        }
        call = openai_router.ProviderCall(
            "https://openrouter.ai/api/v1", "key", json.dumps(sent), "chat-1", 0, None
        )

        with patch.object(lf, "prompt_parts", side_effect=RuntimeError("bad body")):
            fields = lf._openrouter_trace_fields(
                trace=MagicMock(trace_id="c" * 32, id="d" * 16),
                trace_metadata={"chat_id": "chat-1"},
                user=None,
                metadata={},
                payload=payload,
            )
            body = json.loads(openai_router.resent_payload(call, 1, "cache-keepalive"))

        self.assertNotIn("prompt_parts", fields["trace"])
        self.assertEqual(fields["trace"]["generation_name"], "llm")
        self.assertEqual(fields["trace"]["trace_id"], "c" * 32)
        self.assertNotIn("prompt_parts", body["trace"])
        self.assertEqual(body["trace"]["generation_name"], "cache-keepalive")

    def test_non_text_blocks_count_as_attachment_blocks(self):
        image = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}}
        made_up = {"type": "made_up_block", "made_up_block": {"data": "AA"}}
        payload = {
            "messages": [
                {
                    "role": "user",
                    "content": [{"type": "text", "text": "see"}, image, made_up],
                },
            ]
        }

        self.assertEqual(
            lf.prompt_parts(payload),
            [["conversation", None, 3], ["attachments", None, 2]],
        )


if __name__ == "__main__":
    unittest.main()
