"""A link planted in a chat's files is never followed out of the chat."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from open_webui.utils import artifacts

CHAT = "chat-links"


class ArtifactSymlinkTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name).resolve()
        self.outside = base / "server"
        self.outside.mkdir()
        (self.outside / "secret.txt").write_text("server secret\n")
        self.artifacts_dir = base / "artifacts"
        self.patches = [
            patch.object(artifacts, "ARTIFACTS_DIR", self.artifacts_dir),
            patch.object(artifacts, "own_sandbox_path"),
        ]
        for p in self.patches:
            p.start()
        artifacts._artifacts_root.cache_clear()
        self.root = artifacts.chat_sandbox(CHAT)
        folder = self.root / "results"
        folder.mkdir()
        (folder / "real.txt").write_text("mine\n")
        (folder / "leak.txt").symlink_to(self.outside / "secret.txt")
        (folder / "tree").symlink_to(self.outside, target_is_directory=True)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        artifacts._artifacts_root.cache_clear()
        self.tmp.cleanup()

    def test_copying_a_folder_does_not_copy_what_its_links_point_to(self):
        artifacts.copy_intermediate_result(CHAT, "results", "in")
        copied = self.root / artifacts.INTERMEDIATE_RESULTS_DIRNAME / "results"
        self.assertEqual((copied / "real.txt").read_text(), "mine\n")
        self.assertTrue((copied / "leak.txt").is_symlink())
        self.assertTrue((copied / "tree").is_symlink())
        self.assertFalse((copied / "tree").is_dir() and not (copied / "tree").is_symlink())

    def test_listing_skips_links(self):
        paths = {entry["path"] for entry in artifacts.list_artifacts(CHAT, provenance=False)}
        self.assertIn("results/real.txt", paths)
        self.assertFalse([p for p in paths if "leak" in p or "tree" in p or "secret" in p])

    def test_folder_setup_owns_nothing_outside_the_chat(self):
        with patch.object(artifacts, "own_sandbox_path") as own:
            artifacts.make_sandbox_dir(self.root / "results" / "tree", self.root)
        owned = [call.args[0] for call in own.call_args_list]
        self.assertFalse([p for p in owned if self.outside == p or self.outside in p.parents], owned)

    def test_chown_does_not_follow_a_link(self):
        for p in self.patches:
            p.stop()
        self.patches = []
        with patch.object(os, "chown") as chown, patch.object(os, "chmod"):
            artifacts.own_sandbox_path(self.root / "results" / "real.txt")
        self.assertIs(chown.call_args.kwargs.get("follow_symlinks"), False)
