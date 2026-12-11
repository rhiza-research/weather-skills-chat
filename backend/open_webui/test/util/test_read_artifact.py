from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from open_webui.utils.builtin_tools import (
    ARTIFACT_FULL_TEXT_MAX_CHARS,
    PNG_TRAILER,
    _rag_from_artifact_file,
    read_artifact,
)
from open_webui.utils.middleware import files_ready_for_model
from open_webui.utils.model_messages import (
    attach_read_artifact_images,
    read_artifact_image_urls,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16 + PNG_TRAILER


class ReadArtifactImageUrlsTest(unittest.TestCase):
    def test_collects_only_read_artifact_data_urls(self):
        blocks = [
            {
                "type": "tool_calls",
                "content": [
                    {"id": "c1", "function": {"name": "display_image"}},
                    {"id": "c2", "function": {"name": "read_artifact"}},
                ],
                "results": [
                    {
                        "tool_call_id": "c1",
                        "files": ["data:image/png;base64,display"],
                    },
                    {
                        "tool_call_id": "c2",
                        "files": ["data:image/png;base64,read"],
                    },
                ],
            }
        ]
        self.assertEqual(
            read_artifact_image_urls(blocks), [(None, "data:image/png;base64,read")]
        )

    def test_appends_image_after_tool_results(self):
        messages = [
            {"role": "user", "content": "Look at photo.png"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "c2",
                        "type": "function",
                        "function": {"name": "read_artifact", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "c2", "content": "approved"},
        ]
        blocks = [
            {
                "type": "tool_calls",
                "content": [{"id": "c2", "function": {"name": "read_artifact"}}],
                "results": [
                    {
                        "tool_call_id": "c2",
                        "files": ["data:image/png;base64,abc"],
                    }
                ],
            }
        ]
        out = attach_read_artifact_images(messages, blocks)
        self.assertEqual(out[0]["content"], "Look at photo.png")
        self.assertEqual(out[-1]["role"], "user")
        content = out[-1]["content"]
        self.assertEqual(content[0]["type"], "text")
        self.assertIn("read_artifact", content[0]["text"])
        self.assertEqual(
            content[1],
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,abc"}},
        )

    def test_labels_each_files_images_with_its_path(self):
        def call(call_id, path):
            arguments = json.dumps({"path": path})
            function = {"name": "read_artifact", "arguments": arguments}
            return {"id": call_id, "function": function}

        a1, a2, b1 = (f"data:image/jpeg;base64,{n}" for n in ("a1", "a2", "b1"))
        blocks = [
            {
                "type": "tool_calls",
                "content": [call("c1", "a.pdf"), call("c2", "b.pdf")],
                "results": [
                    {"tool_call_id": "c1", "files": [a1, a2]},
                    {"tool_call_id": "c2", "files": [b1]},
                ],
            }
        ]
        content = attach_read_artifact_images([], blocks)[-1]["content"]
        shown = [p.get("text") or p["image_url"]["url"] for p in content[1:]]
        self.assertEqual(shown, ["`a.pdf`:", a1, a2, "`b.pdf`:", b1])

    def test_does_not_replay_image_after_later_tool_wave(self):
        messages = [
            {"role": "user", "content": "fix the plot"},
            {"role": "assistant", "content": None, "tool_calls": []},
            {"role": "tool", "tool_call_id": "c2", "content": "approved"},
            {"role": "assistant", "content": None, "tool_calls": []},
            {"role": "tool", "tool_call_id": "p1", "content": "plotted"},
        ]
        blocks = [
            {
                "type": "tool_calls",
                "content": [{"id": "c2", "function": {"name": "read_artifact"}}],
                "results": [
                    {
                        "tool_call_id": "c2",
                        "files": ["data:image/png;base64,stale"],
                    }
                ],
            },
            {"type": "text", "content": ""},
            {
                "type": "tool_calls",
                "content": [{"id": "p1", "function": {"name": "plot"}}],
                "results": [{"tool_call_id": "p1", "content": "plotted"}],
            },
        ]
        out = attach_read_artifact_images(messages, blocks)
        self.assertEqual(out, messages)
        self.assertFalse(
            any(
                isinstance(m.get("content"), list)
                and any(part.get("type") == "image_url" for part in m["content"])
                for m in out
            )
        )


class FilesReadyForModelTest(unittest.TestCase):
    def test_skips_images_and_awaiting_approval(self):
        files = [
            {"type": "collection", "id": "kb"},
            {"type": "file", "name": "notes.csv", "awaitingApproval": True},
            {"type": "file", "name": "ready.csv"},
            {"type": "image", "url": "data:image/png;base64,abc"},
        ]
        ready = files_ready_for_model(files)
        self.assertEqual(
            [(item.get("type"), item.get("name") or item.get("id")) for item in ready],
            [("collection", "kb"), ("file", "ready.csv")],
        )


class ReadArtifactBuiltinTest(unittest.TestCase):
    def test_read_artifact_is_always_available(self):
        from open_webui.utils.builtin_tools import get_builtin_tools

        tools = get_builtin_tools({"__metadata__": {"features": {}}})
        self.assertIn("read_artifact", tools)
        self.assertEqual(tools["read_artifact"]["spec"]["name"], "read_artifact")


class ReadArtifactToolTest(unittest.IsolatedAsyncioTestCase):
    async def test_rejects_temporary_chat(self):
        out = await read_artifact(
            path="a.csv", __user__={"id": "u1"}, __metadata__={"chat_id": "local"}
        )
        self.assertIn("temporary chat", out)

    async def test_decline_does_not_send_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            chat_id = "chat-read"
            root = artifacts / chat_id
            root.mkdir(parents=True)
            (root / "notes.csv").write_text("a,b\n1,2\n", encoding="utf-8")

            event_call = AsyncMock(return_value=False)
            user = MagicMock(id="u1")
            chat = MagicMock()
            with (
                patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts),
                patch("open_webui.utils.builtin_tools.Users") as users,
                patch("open_webui.utils.builtin_tools.Chats") as chats,
                patch("open_webui.utils.builtin_tools.can_read_chat", return_value=True),
            ):
                users.get_user_by_id.return_value = user
                chats.get_chat_by_id.return_value = chat
                out = await read_artifact(
                    path="notes.csv",
                    __user__={"id": "u1"},
                    __metadata__={"chat_id": chat_id},
                    __event_call__=event_call,
                )

            self.assertIn("declined", out)
            event_call.assert_awaited_once()
            payload = event_call.await_args.args[0]
            self.assertEqual(payload["type"], "confirmation")
            self.assertIn("notes.csv", payload["data"]["message"])

    async def test_approved_image_reads_from_sandbox(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            chat_id = "chat-img"
            root = artifacts / chat_id
            root.mkdir(parents=True)
            (root / "photo.png").write_bytes(PNG)

            event_call = AsyncMock(return_value=True)
            user = MagicMock(id="u1")
            chat = MagicMock()
            with (
                patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts),
                patch("open_webui.utils.builtin_tools.Users") as users,
                patch("open_webui.utils.builtin_tools.Chats") as chats,
                patch("open_webui.utils.builtin_tools.can_read_chat", return_value=True),
                patch(
                    "open_webui.utils.builtin_tools.display_image",
                    return_value=["Showing `photo.png`.", "data:image/png;base64,fromdisk"],
                ) as display,
            ):
                users.get_user_by_id.return_value = user
                chats.get_chat_by_id.return_value = chat
                out = await read_artifact(
                    path="photo.png",
                    __user__={"id": "u1"},
                    __metadata__={"chat_id": chat_id},
                    __event_call__=event_call,
                )

            self.assertEqual(
                out,
                [
                    (
                        "The user approved reading `photo.png`. "
                        "The image is attached as a vision input after this tool result."
                    ),
                    "data:image/png;base64,fromdisk",
                ],
            )
            display.assert_called_once()
            self.assertEqual(display.call_args.kwargs["path"], "photo.png")

    async def test_approved_csv_indexes_from_sandbox(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            chat_id = "chat-csv"
            root = artifacts / chat_id
            root.mkdir(parents=True)
            (root / "notes.csv").write_text("a,b\n1,2\n", encoding="utf-8")

            event_call = AsyncMock(return_value=True)
            user = MagicMock(id="u1")
            chat = MagicMock()
            request = MagicMock()
            with (
                patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts),
                patch("open_webui.utils.builtin_tools.Users") as users,
                patch("open_webui.utils.builtin_tools.Chats") as chats,
                patch("open_webui.utils.builtin_tools.can_read_chat", return_value=True),
                patch(
                    "open_webui.utils.builtin_tools._rag_from_artifact_file",
                    new_callable=AsyncMock,
                    return_value="<source id=\"1\">a,b</source>",
                ) as rag,
            ):
                users.get_user_by_id.return_value = user
                chats.get_chat_by_id.return_value = chat
                out = await read_artifact(
                    path="notes.csv",
                    __user__={"id": "u1"},
                    __metadata__={"chat_id": chat_id},
                    __event_call__=event_call,
                    __request__=request,
                    __messages__=[{"role": "user", "content": "summarize this"}],
                    __model__={"id": "demo"},
                )

            self.assertIn("notes.csv", out)
            rag.assert_awaited_once()
            self.assertEqual(rag.await_args.args[2], "notes.csv")
            self.assertEqual(rag.await_args.args[3].name, "notes.csv")
            self.assertTrue(rag.await_args.args[3].is_file())

    async def test_pdf_sends_text_and_page_images(self):
        from fpdf import FPDF

        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            chat_id = "chat-pdf"
            root = artifacts / chat_id
            root.mkdir(parents=True)
            pdf = FPDF()
            for _ in range(2):
                pdf.add_page()
            pdf.output(str(root / "report.pdf"))

            with (
                patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts),
                patch("open_webui.utils.builtin_tools.Users"),
                patch("open_webui.utils.builtin_tools.Chats"),
                patch("open_webui.utils.builtin_tools.can_read_chat", return_value=True),
                patch(
                    "open_webui.utils.builtin_tools._rag_from_artifact_file",
                    new_callable=AsyncMock,
                    return_value="<source>report text</source>",
                ),
            ):
                read = lambda: read_artifact(
                    path="report.pdf",
                    __user__={"id": "u1"},
                    __metadata__={"chat_id": chat_id},
                    __event_call__=AsyncMock(return_value=True),
                    __request__=MagicMock(),
                )
                out = await read()
                with patch(
                    "open_webui.utils.builtin_tools.pdf_page_images",
                    side_effect=RuntimeError("damaged"),
                ):
                    unrendered = await read()

            self.assertIn("report text", unrendered)
            self.assertIn("could not be shown as images", unrendered)
            self.assertIn("report text", out[0])
            self.assertIn("Pages 1–2 of 2 are attached as images", out[0])
            self.assertEqual(len(out), 3)
            self.assertTrue(all(u.startswith("data:image/jpeg;base64,") for u in out[1:]))

    def test_pdf_render_times_out(self):
        import multiprocessing

        from fpdf import FPDF

        from open_webui.utils import pdf_pages

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.pdf"
            pdf = FPDF()
            pdf.add_page()
            pdf.output(str(path))
            with (
                patch.object(pdf_pages, "PDF_RENDER_TIMEOUT_S", 0.01),
                self.assertRaises(multiprocessing.TimeoutError),
            ):
                pdf_pages.pdf_page_images(path)

    async def test_refuses_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            chat_id = "chat-dir"
            root = artifacts / chat_id
            (root / "plots").mkdir(parents=True)

            event_call = AsyncMock(return_value=True)
            user = MagicMock(id="u1")
            chat = MagicMock()
            with (
                patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts),
                patch("open_webui.utils.builtin_tools.Users") as users,
                patch("open_webui.utils.builtin_tools.Chats") as chats,
                patch("open_webui.utils.builtin_tools.can_read_chat", return_value=True),
            ):
                users.get_user_by_id.return_value = user
                chats.get_chat_by_id.return_value = chat
                out = await read_artifact(
                    path="plots",
                    __user__={"id": "u1"},
                    __metadata__={"chat_id": chat_id},
                    __event_call__=event_call,
                )

            self.assertIn("folder", out)
            event_call.assert_not_awaited()

    async def test_headless_session_does_not_send(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            chat_id = "chat-headless"
            root = artifacts / chat_id
            root.mkdir(parents=True)
            (root / "notes.csv").write_text("a,b\n", encoding="utf-8")

            event_call = AsyncMock(
                return_value={"error": "Client-side execution is unavailable"}
            )
            user = MagicMock(id="u1")
            chat = MagicMock()
            with (
                patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts),
                patch("open_webui.utils.builtin_tools.Users") as users,
                patch("open_webui.utils.builtin_tools.Chats") as chats,
                patch("open_webui.utils.builtin_tools.can_read_chat", return_value=True),
            ):
                users.get_user_by_id.return_value = user
                chats.get_chat_by_id.return_value = chat
                out = await read_artifact(
                    path="notes.csv",
                    __user__={"id": "u1"},
                    __metadata__={"chat_id": chat_id},
                    __event_call__=event_call,
                )

            self.assertIn("declined", out)

    async def test_rag_from_artifact_indexes_then_uses_files_handler(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "notes.csv"
            path.write_text("a,b\n1,2\n", encoding="utf-8")
            request = MagicMock()
            request.app.state.config.BYPASS_EMBEDDING_AND_RETRIEVAL = False
            request.app.state.config.RAG_FULL_CONTEXT = False
            user = MagicMock()
            doc = MagicMock(page_content="a" * (ARTIFACT_FULL_TEXT_MAX_CHARS + 1), metadata={})
            loader = MagicMock()
            loader.load.return_value = [doc]
            with (
                patch(
                    "open_webui.utils.builtin_tools._content_loader",
                    return_value=loader,
                ),
                patch(
                    "open_webui.routers.retrieval.save_docs_to_vector_db"
                ) as save_docs,
                patch(
                    "open_webui.utils.builtin_tools._insert_rag_for_file",
                    new_callable=AsyncMock,
                    return_value="indexed",
                ) as insert,
            ):
                out = await _rag_from_artifact_file(
                    request,
                    user,
                    "notes.csv",
                    path,
                    [{"role": "user", "content": "q"}],
                    "demo",
                )

            self.assertEqual(out, "indexed")
            loader.load.assert_called_once()
            self.assertEqual(loader.load.call_args.args[2], str(path))
            save_docs.assert_called_once()
            file_item = insert.await_args.args[2]
            self.assertEqual(file_item["name"], "notes.csv")
            self.assertIn("collection_name", file_item)
            self.assertNotEqual(file_item.get("context"), "full")

    async def test_rag_from_artifact_sends_short_text_whole(self):
        request = MagicMock()
        request.app.state.config.BYPASS_EMBEDDING_AND_RETRIEVAL = False
        request.app.state.config.RAG_FULL_CONTEXT = False
        loader = MagicMock()
        loader.load.return_value = [MagicMock(page_content="a,b 1,2", metadata={})]
        with (
            patch("open_webui.utils.builtin_tools._content_loader", return_value=loader),
            patch("open_webui.routers.retrieval.save_docs_to_vector_db") as save_docs,
            patch(
                "open_webui.utils.builtin_tools._insert_rag_for_file",
                new_callable=AsyncMock,
            ) as insert,
        ):
            await _rag_from_artifact_file(
                request, MagicMock(), "notes.csv", Path("notes.csv"), [], "demo"
            )

        save_docs.assert_not_called()
        file_item = insert.await_args.args[2]
        self.assertEqual(file_item["context"], "full")
        self.assertEqual(file_item["file"]["data"]["content"], "a,b 1,2")


class ReadFilesSwitchTest(unittest.IsolatedAsyncioTestCase):
    """The Read files switch: on reads without asking, off asks in a chat and
    refuses in a scheduled task, which has no one to ask."""

    async def _read(self, metadata, event_call):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            root = artifacts / "chat-switch"
            root.mkdir(parents=True)
            (root / "photo.png").write_bytes(PNG)
            with (
                patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts),
                patch("open_webui.utils.builtin_tools.Users") as users,
                patch("open_webui.utils.builtin_tools.Chats"),
                patch("open_webui.utils.builtin_tools.can_read_chat", return_value=True),
                patch(
                    "open_webui.utils.builtin_tools.display_image",
                    return_value=["Showing `photo.png`.", "data:image/png;base64,x"],
                ),
            ):
                users.get_user_by_id.return_value = MagicMock(id="u1")
                return await read_artifact(
                    path="photo.png",
                    __user__={"id": "u1"},
                    __metadata__={"chat_id": "chat-switch", **metadata},
                    __event_call__=event_call,
                )

    async def test_on_reads_without_asking(self):
        event_call = AsyncMock(return_value=False)
        out = await self._read({"features": {"read_artifacts": True}}, event_call)
        event_call.assert_not_awaited()
        self.assertEqual(out[1], "data:image/png;base64,x")
        self.assertIn("without asking", out[0])

    async def test_on_reads_in_a_scheduled_task(self):
        event_call = AsyncMock(return_value={"error": "unavailable"})
        out = await self._read(
            {"headless": True, "features": {"read_artifacts": True}}, event_call
        )
        event_call.assert_not_awaited()
        self.assertEqual(out[1], "data:image/png;base64,x")

    async def test_off_asks_in_a_chat(self):
        event_call = AsyncMock(return_value=True)
        out = await self._read({"features": {"read_artifacts": False}}, event_call)
        event_call.assert_awaited_once()
        self.assertIn("approved", out[0])

    async def test_off_refuses_in_a_scheduled_task(self):
        event_call = AsyncMock(return_value={"error": "unavailable"})
        out = await self._read({"headless": True}, event_call)
        event_call.assert_not_awaited()
        self.assertIn("may not read any files", out)
        self.assertIn("task's page", out)

    async def test_allowed_pattern_reads_without_asking(self):
        event_call = AsyncMock(return_value=False)
        out = await self._read(
            {"headless": True, "features": {"read_artifact_paths": ["*.png"]}},
            event_call,
        )
        event_call.assert_not_awaited()
        self.assertEqual(out[1], "data:image/png;base64,x")

    async def test_other_pattern_still_refuses_in_a_scheduled_task(self):
        event_call = AsyncMock(return_value=True)
        out = await self._read(
            {"headless": True, "features": {"read_artifact_paths": ["*.csv"]}},
            event_call,
        )
        event_call.assert_not_awaited()
        self.assertIn("only files matching `*.csv`", out)
        self.assertIn("`photo.png` is not one of them", out)

    async def test_wider_answers_apply_to_later_reads(self):
        for answer, key, expected in (
            ("all_files", "read_artifacts", True),
            ("this_file", "read_artifact_paths", ["photo.png"]),
        ):
            features = {}
            event_call = AsyncMock(return_value=answer)
            out = await self._read({"features": features}, event_call)
            self.assertEqual(out[1], "data:image/png;base64,x")
            self.assertEqual(features[key], expected)
            payload = event_call.await_args.args[0]["data"]
            self.assertEqual(payload["path"], "photo.png")
            self.assertIn(answer, [c["value"] for c in payload["choices"]])


class GlobMatchTest(unittest.TestCase):
    def test_unix_glob_rules(self):
        from open_webui.utils.builtin_tools import glob_match

        cases = [
            ("plots/a.png", "plots/*.png", True),
            ("plots/old/a.png", "plots/*.png", False),
            ("plots/old/a.png", "plots/**/*.png", True),
            ("plots/a.png", "plots/**/*.png", True),
            ("a.csv", "**/*.csv", True),
            ("data/x/y.csv", "**/*.csv", True),
            ("data/y.csv", "*.csv", False),
            ("a1.csv", "a?.csv", True),
            ("a/b", "a?b", False),
            ("b.csv", "[ab].csv", True),
        ]
        for path, pattern, expected in cases:
            with self.subTest(path=path, pattern=pattern):
                self.assertEqual(glob_match(path, pattern), expected)
