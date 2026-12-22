from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from open_webui.utils.builtin_tools import (
    PNG_TRAILER,
    display_image,
    fit_image_for_model,
    looks_like_display_image,
    wait_for_sandbox_image,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16 + PNG_TRAILER


class LooksLikeDisplayImageTest(unittest.TestCase):
    def test_png_jpeg_gif_webp(self):
        self.assertTrue(looks_like_display_image(PNG, ".png"))
        self.assertTrue(looks_like_display_image(b"\xff\xd8\xff\xe0rest\xff\xd9", ".jpg"))
        self.assertTrue(looks_like_display_image(b"GIF89a....;", ".gif"))
        self.assertTrue(looks_like_display_image(b"RIFF\x08\x00\x00\x00WEBP....", ".webp"))

    def test_cut_short_images_are_rejected(self):
        """A file read before the runner's write arrived keeps its signature."""
        self.assertFalse(looks_like_display_image(PNG[:-6], ".png"))
        self.assertFalse(looks_like_display_image(b"\xff\xd8\xff\xe0rest", ".jpg"))
        self.assertFalse(looks_like_display_image(b"GIF89a....", ".gif"))
        self.assertFalse(looks_like_display_image(b"RIFF\x20\x00\x00\x00WEBP....", ".webp"))

    def test_empty_and_wrong_magic_are_rejected(self):
        self.assertFalse(looks_like_display_image(b"", ".png"))
        self.assertFalse(looks_like_display_image(b"{}", ".png"))
        self.assertFalse(looks_like_display_image(b"PK\x03\x04zip", ".png"))


class WaitForSandboxImageTest(unittest.TestCase):
    """The wait runs in the tool's worker thread; a skill writes the file meanwhile."""

    def test_waits_for_file_to_appear_with_magic(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "plot.png"
            writer = threading.Timer(0.05, target.write_bytes, args=(PNG,))
            writer.start()
            data = wait_for_sandbox_image(target, ".png", timeout_s=1.0, interval_s=0.02)
            writer.join()
            self.assertEqual(data, PNG)

    def test_ignores_empty_placeholder_until_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "plot.png"
            target.write_bytes(b"")
            writer = threading.Timer(0.05, target.write_bytes, args=(PNG,))
            writer.start()
            data = wait_for_sandbox_image(target, ".png", timeout_s=1.0, interval_s=0.02)
            writer.join()
            self.assertEqual(data, PNG)

    def test_waits_for_cut_short_png_to_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "plot.png"
            target.write_bytes(PNG[:-6])
            writer = threading.Timer(0.05, target.write_bytes, args=(PNG,))
            writer.start()
            data = wait_for_sandbox_image(target, ".png", timeout_s=1.0, interval_s=0.02)
            writer.join()
            self.assertEqual(data, PNG)

    def test_timeout_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "missing.png"
            data = wait_for_sandbox_image(target, ".png", timeout_s=0.08, interval_s=0.02)
            self.assertIsNone(data)


class DisplayImageToolTest(unittest.TestCase):
    def test_returns_data_url_for_png(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            chat_id = "chat-img"
            root = artifacts / chat_id
            (root / "intermediate_results").mkdir(parents=True)
            (root / "plot.png").write_bytes(PNG)

            user = MagicMock(id="u1")
            chat = MagicMock()
            with (
                patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts),
                patch("open_webui.utils.builtin_tools.Users") as users,
                patch("open_webui.utils.builtin_tools.Chats") as chats,
                patch("open_webui.utils.builtin_tools.can_read_chat", return_value=True),
                patch("open_webui.utils.builtin_tools.DISPLAY_IMAGE_WAIT_S", 0.2),
                patch("open_webui.utils.builtin_tools.DISPLAY_IMAGE_POLL_S", 0.02),
            ):
                users.get_user_by_id.return_value = user
                chats.get_chat_by_id.return_value = chat
                out = display_image(
                    "plot.png",
                    __user__={"id": "u1"},
                    __metadata__={"chat_id": chat_id},
                )

            self.assertIsInstance(out, list)
            self.assertIn("plot.png", out[0])
            self.assertTrue(out[1].startswith("data:image/png;base64,"))


class FitImageForModelTest(unittest.TestCase):
    def _png(self, size, noise=False):
        import io
        import os

        from PIL import Image

        image = (
            Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3))
            if noise
            else Image.new("RGB", size, "white")
        )
        out = io.BytesIO()
        image.save(out, format="PNG")
        return out.getvalue()

    def _fit(self, data, **limits):
        with patch.multiple("open_webui.utils.builtin_tools", **limits):
            return fit_image_for_model(data, "image/png")

    def test_image_a_model_can_take_is_unchanged(self):
        data = self._png((1200, 800))
        self.assertEqual(fit_image_for_model(data, "image/png"), (data, "image/png", ""))

    def test_too_many_bytes_is_reencoded_at_full_size(self):
        data = self._png((1200, 800))
        out, mime, note = self._fit(data, MODEL_IMAGE_MAX_BYTES=len(data) - 1)
        self.assertEqual((mime, note), ("image/webp", ""))
        self.assertLess(len(out), len(data))

    def test_too_wide_is_scaled_to_the_side_limit(self):
        out, mime, note = self._fit(self._png((2000, 1000)), MODEL_IMAGE_MAX_SIDE=1000)
        self.assertEqual(mime, "image/webp")
        self.assertEqual(note, " Scaled down from 2000×1000; the file is unchanged.")

    def test_still_too_many_bytes_is_scaled_until_it_fits(self):
        out, _, note = self._fit(self._png((800, 800), noise=True), MODEL_IMAGE_MAX_BYTES=50_000)
        self.assertLessEqual(len(out), 50_000)
        self.assertEqual(note, " Scaled down from 800×800; the file is unchanged.")

    def test_large_unreadable_image_raises(self):
        with self.assertRaises(Exception):
            fit_image_for_model(PNG + b"\x00" * 4_000_000, "image/png")


class DisplayHtmlToolTest(unittest.TestCase):
    def _show(self, root_files: dict, path: str):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            root = artifacts / "chat-html"
            root.mkdir(parents=True)
            for name, data in root_files.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_bytes(data)
            with (
                patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts),
                patch("open_webui.utils.builtin_tools.Users") as users,
                patch("open_webui.utils.builtin_tools.Chats") as chats,
                patch("open_webui.utils.builtin_tools.can_read_chat", return_value=True),
                patch("open_webui.utils.builtin_tools.DISPLAY_IMAGE_WAIT_S", 0.1),
                patch("open_webui.utils.builtin_tools.DISPLAY_IMAGE_POLL_S", 0.02),
            ):
                users.get_user_by_id.return_value = MagicMock(id="u1")
                chats.get_chat_by_id.return_value = MagicMock()
                return display_image(
                    path, __user__={"id": "u1"}, __metadata__={"chat_id": "chat-html"}
                )

    def test_html_is_shown_to_the_user_and_nothing_sent_to_the_model(self):
        page = b"<html><head><script src='https://cdn.plot.ly/plotly-2.35.2.min.js'></script></head></html>"
        out = self._show({"plots/sst.html": page}, "plots/sst.html")
        self.assertIsInstance(out, str)
        self.assertTrue(out.startswith("Showing `plots/sst.html`"))
        self.assertIn("You cannot see it", out)
        self.assertNotIn("data:", out)

    def test_missing_html_says_not_found(self):
        out = self._show({}, "nope.html")
        self.assertEqual(out, "File not found: `nope.html`")

    def test_png_that_never_completes_says_try_again(self):
        out = self._show({"plot.png": PNG[:-6]}, "plot.png")
        self.assertEqual(
            out,
            "`plot.png` is not a complete image yet. It may still be being "
            "written; try again in a moment.",
        )

    def test_other_types_are_still_rejected(self):
        out = self._show({"data.csv": b"a,b\n"}, "data.csv")
        self.assertTrue(out.startswith("Unsupported type"))
        self.assertIn(".html", out)
