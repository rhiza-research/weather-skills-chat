"""checkout_ref publishes a shallow working tree without .git."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from unittest.mock import patch

from open_webui.utils.skills import (
    SkillInstallError,
    _clean_ref,
    _require_public_host,
    checkout_ref,
)


def _git(args: list[str], cwd: Path) -> None:
    subprocess.run(
        ["git", "-c", "user.email=test@example.com", "-c", "user.name=test", *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
    )


class GitAddressTest(unittest.TestCase):
    def test_refuses_addresses_that_are_not_public(self):
        for url in (
            "https://127.0.0.1/x.git",
            "https://10.0.0.5/x.git",
            "https://169.254.169.254/x.git",
            "https://localhost/x.git",
            "/tmp/some/repo",
            "file:///tmp/some/repo",
        ):
            with self.assertRaises(SkillInstallError, msg=url):
                _require_public_host(url)

    def test_accepts_a_public_address(self):
        with patch(
            "open_webui.retrieval.web.utils.resolve_hostname",
            return_value=(["140.82.112.3"], []),
        ):
            _require_public_host("https://github.com/org/demo.git")

    def test_refuses_refs_that_look_like_options(self):
        for ref in ("--upload-pack=x", "-f", "", "a b", "main;x"):
            with self.assertRaises(SkillInstallError, msg=ref):
                _clean_ref(ref)
        self.assertEqual(_clean_ref(" v1.2.3 "), "v1.2.3")
        self.assertEqual(_clean_ref("feature/x_y-z"), "feature/x_y-z")

    def test_checkout_checks_the_address_before_fetching(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SkillInstallError):
                checkout_ref(Path(tmp) / "dest", "https://10.0.0.5/x.git", "main")


# These use a local folder as the remote, to test what gets published.
@patch("open_webui.utils.skills._require_public_host", lambda url: None)
@patch("open_webui.utils.skills.GIT_OPTIONS", [])
class CheckoutRefTest(unittest.TestCase):
    def test_shallow_publish_omits_git_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            dest = root / "dest"
            src.mkdir()
            (src / "README.md").write_text("hello\n", encoding="utf-8")
            skills = src / "skills" / "demo"
            skills.mkdir(parents=True)
            (skills / "SKILL.md").write_text("---\nname: demo\n---\n", encoding="utf-8")

            _git(["init"], cwd=src)
            _git(["add", "."], cwd=src)
            _git(["commit", "-m", "init"], cwd=src)
            _git(["branch", "-M", "main"], cwd=src)

            sha = checkout_ref(dest, str(src), "main")

            self.assertTrue(sha)
            self.assertTrue((dest / "README.md").is_file())
            self.assertTrue((dest / "skills" / "demo" / "SKILL.md").is_file())
            self.assertFalse((dest / ".git").exists())

    def test_replace_existing_dest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            dest = root / "dest"
            src.mkdir()
            (src / "a.txt").write_text("a\n", encoding="utf-8")
            _git(["init"], cwd=src)
            _git(["add", "."], cwd=src)
            _git(["commit", "-m", "init"], cwd=src)
            _git(["branch", "-M", "main"], cwd=src)

            dest.mkdir()
            (dest / "stale.txt").write_text("old\n", encoding="utf-8")
            (dest / ".git").mkdir()

            checkout_ref(dest, str(src), "main")

            self.assertTrue((dest / "a.txt").is_file())
            self.assertFalse((dest / "stale.txt").exists())
            self.assertFalse((dest / ".git").exists())


if __name__ == "__main__":
    unittest.main()
