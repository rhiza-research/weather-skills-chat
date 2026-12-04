"""checkout_ref publishes a shallow working tree without .git."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from unittest.mock import MagicMock, patch

from open_webui.utils.skills import (
    GIT_DISCOVERY,
    SkillInstallError,
    _clean_ref,
    _public_remote,
    _require_public_host,
    checkout_ref,
)


def _reply(status, location=None):
    reply = MagicMock(status_code=status)
    reply.headers = {"Location": location} if location else {}
    return reply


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

    def _follow(self, replies):
        with (
            patch("open_webui.utils.skills._require_public_host") as check,
            patch("requests.get", side_effect=replies) as get,
        ):
            return _public_remote("https://git.example/old/repo.git"), check, get

    def test_a_moved_repository_is_followed_to_its_new_address(self):
        new = "https://git.example/new/repo"
        url, check, get = self._follow([_reply(301, new + GIT_DISCOVERY), _reply(200)])
        self.assertEqual(url, new)
        # Every hop is checked, and no request follows a redirect by itself.
        self.assertEqual([c.args[0] for c in check.call_args_list], ["https://git.example/old/repo.git", new])
        self.assertTrue(all(c.kwargs["allow_redirects"] is False for c in get.call_args_list))

    def test_a_redirect_to_an_internal_or_non_https_address_is_refused(self):
        for target in ("http://git.example/new/repo", "https://10.0.0.5/new/repo"):
            with patch("requests.get", side_effect=[_reply(302, target + GIT_DISCOVERY)]), patch(
                "open_webui.retrieval.web.utils.resolve_hostname",
                side_effect=lambda host: ([host if host[0].isdigit() else "140.82.112.3"], []),
            ):
                with self.assertRaises(SkillInstallError, msg=target):
                    _public_remote("https://git.example/old/repo.git")

    def test_a_redirect_away_from_a_repository_or_in_a_loop_is_refused(self):
        with self.assertRaises(SkillInstallError):
            self._follow([_reply(302, "https://git.example/login")])
        loop = [_reply(302, "https://git.example/a" + GIT_DISCOVERY)] * 10
        with self.assertRaises(SkillInstallError):
            self._follow(loop)


# These use a local folder as the remote, to test what gets published.
@patch("open_webui.utils.skills._public_remote", lambda url: url)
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
