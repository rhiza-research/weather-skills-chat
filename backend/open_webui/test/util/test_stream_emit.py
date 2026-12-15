"""Streamed replies: batched sends, a loop that yields, and a fast details repair."""

import asyncio
import json
import random
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from starlette.responses import StreamingResponse

import open_webui.utils.middleware as mw


def _reference_repair(content: str) -> str:
    """The character-by-character version this replaced, kept as the reference."""
    if not content or "<details" not in content:
        return content
    out = []
    depth = 0
    i = 0
    n = len(content)
    open_tag = "<details"
    close_tag = "</details>"
    while i < n:
        if content.startswith(open_tag, i):
            if depth > 0:
                out.append(f"\n{close_tag}\n")
                depth = 0
            out.append(open_tag)
            depth += 1
            i += len(open_tag)
            continue
        if content.startswith(close_tag, i):
            out.append(close_tag)
            depth = max(0, depth - 1)
            i += len(close_tag)
            continue
        out.append(content[i])
        i += 1
    while depth > 0:
        out.append(f"\n{close_tag}")
        depth -= 1
    return "".join(out)


class RepairUnclosedDetailsTest(unittest.TestCase):
    def test_matches_the_reference_on_random_markup(self):
        rng = random.Random(7)
        pieces = [
            "<details",
            "</details>",
            '<details type="reasoning" done="true">',
            "<summary>Thought</summary>",
            "</detail",
            "<detai",
            ">",
            "\n",
            "text ",
            "é",
            "",
        ]
        for _ in range(3000):
            sample = "".join(rng.choice(pieces) for _ in range(rng.randint(0, 25)))
            self.assertEqual(mw.repair_unclosed_details(sample), _reference_repair(sample), repr(sample))

    def test_closes_an_open_block_before_its_sibling(self):
        src = '<details type="reasoning">\nthinking\n<details type="tool_calls">x</details>'
        self.assertEqual(
            mw.repair_unclosed_details(src),
            '<details type="reasoning">\nthinking\n\n</details>\n<details type="tool_calls">x</details>',
        )

    def test_text_without_details_is_returned_as_is(self):
        self.assertEqual(mw.repair_unclosed_details("plain"), "plain")
        self.assertEqual(mw.repair_unclosed_details(""), "")


def _text_stream(n: int, *, mark=None):
    async def body():
        for i in range(n):
            if mark is not None:
                mark.append(i)
            yield f'data: {json.dumps({"choices": [{"delta": {"content": f"w{i} "}}]})}\n\n'
        yield "data: [DONE]\n\n"

    return StreamingResponse(body(), media_type="text/event-stream")


class StreamEmitTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.events = []

        async def emit(event):
            self.events.append(event)

        self.metadata = {"chat_id": "chat-1", "message_id": "msg-1", "session_id": "sess-1"}
        self.user = SimpleNamespace(id="u1", email="u@example.com", name="U", role="user")
        patches = [
            patch.object(mw, "get_event_emitter", return_value=emit),
            patch.object(mw, "get_event_call", return_value=AsyncMock()),
            patch.object(
                mw,
                "Chats",
                MagicMock(
                    **{
                        "get_chat_by_id.return_value": SimpleNamespace(
                            chat={"title": "Title", "history": {"messages": {}}}
                        ),
                        "get_chat_title_by_id.return_value": "Title",
                        "get_chat_revision.return_value": 1,
                        "get_message_by_id_and_message_id.return_value": {},
                    }
                ),
            ),
            patch.object(mw, "get_sorted_filter_ids", return_value=[]),
            patch("open_webui.utils.chat_realtime.save_final_reply", AsyncMock(return_value=1)),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    async def _run(self, response):
        await mw.process_chat_response(
            MagicMock(),
            response,
            {"model": "m", "messages": [], "tools": []},
            self.user,
            self.metadata,
            {"id": "m"},
            [],
            {},
            detach=False,
        )

    def _content_sends(self):
        return [
            e["data"]["content"]
            for e in self.events
            if e.get("type") == "chat:completion"
            and "content" in e.get("data", {})
            and not e["data"].get("done")
        ]

    async def test_sends_are_batched_and_the_last_one_is_complete(self):
        with patch.object(mw, "STREAM_EMIT_INTERVAL_S", 3600):
            await self._run(_text_stream(300))
        sends = self._content_sends()
        # The first delta goes out at once; the rest wait for the end of the stream.
        self.assertEqual(len(sends), 2)
        self.assertEqual(sends[0].strip(), "w0")
        self.assertIn("w299", sends[-1])
        done = [e["data"] for e in self.events if e.get("type") == "chat:completion" and e["data"].get("done")]
        self.assertIn("w299", done[-1]["content"])

    async def test_a_turn_sent_without_a_socket_still_runs_and_finishes(self):
        # A tab whose socket is down sends no session_id; the reply must still be read and saved.
        del self.metadata["session_id"]
        result = await mw.process_chat_response(
            MagicMock(),
            _text_stream(3),
            {"model": "m", "messages": [], "tools": []},
            self.user,
            self.metadata,
            {"id": "m"},
            [],
            {},
            detach=False,
        )
        self.assertNotIsInstance(result, StreamingResponse)
        done = [e["data"] for e in self.events if e.get("type") == "chat:completion" and e["data"].get("done")]
        self.assertIn("w2", done[-1]["content"])

    async def test_without_a_limit_every_delta_is_sent(self):
        with patch.object(mw, "STREAM_EMIT_INTERVAL_S", 0):
            await self._run(_text_stream(50))
        self.assertEqual(len(self._content_sends()), 50)

    async def test_a_buffered_burst_lets_other_tasks_run(self):
        ticks = []
        consumed = []

        async def ticker():
            while True:
                ticks.append(len(consumed))
                await asyncio.sleep(0)

        task = asyncio.create_task(ticker())
        await asyncio.sleep(0)
        ticks.clear()
        try:
            with patch.object(mw, "STREAM_YIELD_INTERVAL_S", 0):
                await self._run(_text_stream(200, mark=consumed))
        finally:
            task.cancel()
        # The ticker ran while the stream was still being read, not only after.
        # The ticker ran throughout the burst, not once or only after it.
        during = {seen for seen in ticks if 0 < seen < 200}
        self.assertGreater(len(during), 50)

    async def test_stop_while_thinking_saves_the_thinking_as_done(self):
        async def body():
            delta = {"reasoning_content": "Let me think"}
            yield f'data: {json.dumps({"choices": [{"delta": delta}]})}\n\n'
            raise asyncio.CancelledError()

        await self._run(StreamingResponse(body(), media_type="text/event-stream"))
        done = [e["data"] for e in self.events if e.get("type") == "chat:completion" and e["data"].get("done")]
        self.assertIn('type="reasoning" done="true"', done[-1]["content"])
        self.assertNotIn('done="false"', done[-1]["content"])

    async def test_stopped_and_failed_replies_carry_the_chat_title(self):
        # The finished-chat notification is titled from this; without it the toast showed a placeholder.
        for error in (asyncio.CancelledError(), RuntimeError("boom")):
            self.events.clear()

            async def body():
                yield f'data: {json.dumps({"choices": [{"delta": {"content": "hi"}}]})}\n\n'
                raise error

            await self._run(StreamingResponse(body(), media_type="text/event-stream"))
            done = [e["data"] for e in self.events if e.get("type") == "chat:completion" and e["data"].get("done")]
            self.assertEqual(done[-1]["title"], "Title", repr(error))


if __name__ == "__main__":
    unittest.main()


class CloseOpenReasoningTest(unittest.TestCase):
    def test_closes_reasoning_that_is_not_last(self):
        blocks = [
            {"type": "reasoning", "content": "a", "started_at": 1.0},
            {"type": "text", "content": "after"},
        ]
        mw.close_open_reasoning_block(blocks)
        self.assertIsNotNone(blocks[0].get("duration"))
        self.assertEqual(len(blocks), 2)

    def test_last_open_reasoning_gets_a_text_block(self):
        blocks = [{"type": "reasoning", "content": "a", "started_at": 1.0}]
        mw.close_open_reasoning_block(blocks)
        self.assertIsNotNone(blocks[0].get("duration"))
        self.assertEqual(blocks[-1], {"type": "text", "content": ""})

    def test_closed_reasoning_is_left_alone(self):
        blocks = [{"type": "reasoning", "content": "a", "ended_at": 2.0, "duration": 1}]
        mw.close_open_reasoning_block(blocks)
        self.assertEqual(blocks, [{"type": "reasoning", "content": "a", "ended_at": 2.0, "duration": 1}])
