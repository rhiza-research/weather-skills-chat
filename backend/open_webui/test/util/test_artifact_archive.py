from __future__ import annotations

import json
import os
import tarfile
import tempfile
import time
import unittest
import zipfile
import zlib
import shutil
import struct
import subprocess
from pathlib import Path
from unittest.mock import patch

from open_webui.utils.artifacts import (
    SandboxCopyError,
    artifact_carryover_note,
    artifact_copy_state,
    list_artifacts,
    mark_copy_started,
    SANDBOX_FILE_MODE,
    SANDBOX_OWNER_UID,
    copy_sandbox,
    copy_upload_into_chat_sandbox,
    create_folder,
    delete_sandbox,
    empty_trash,
    extract_sandbox_archive,
    normalize_sandbox_relpath,
    pack_sandbox_archive,
    pack_sandbox_zip,
    sandbox_tree_size,
    TooManyFilesToSize,
    write_bytes,
)


class NormalizePathTest(unittest.TestCase):
    def test_strips_slashes(self):
        self.assertEqual(normalize_sandbox_relpath("/plots/a.png"), "plots/a.png")

    def test_rejects_parent_segments(self):
        with self.assertRaises(ValueError):
            normalize_sandbox_relpath("../secret")
        with self.assertRaises(ValueError):
            normalize_sandbox_relpath("foo/../../secret")


class CreateFolderTest(unittest.TestCase):
    def test_new_subfolders_are_group_writable(self):
        import stat

        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            with patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts):
                result = create_folder("chat-1", "plots/weekly")
                weekly = artifacts / "chat-1" / "plots" / "weekly"
                plots = weekly.parent
                self.assertTrue(result["created"])
                self.assertTrue(weekly.is_dir())
                for path in (weekly, plots):
                    mode = stat.S_IMODE(path.stat().st_mode)
                    self.assertTrue(mode & stat.S_IWGRP, f"{path} not group-writable: {oct(mode)}")
                    self.assertTrue(mode & stat.S_ISGID, f"{path} missing setgid: {oct(mode)}")


class ArtifactCarryoverNoteTest(unittest.TestCase):
    def test_lists_every_file_with_skills_for_the_first_ones(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            with patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts), patch(
                "open_webui.utils.artifacts.ARTIFACT_NOTE_PROVENANCE_FILES", 1
            ), patch(
                "open_webui.utils.artifacts._provenance_for_entry",
                return_value={"crumbs": ["chirps-fetch", "plot"]},
            ) as provenance:
                write_bytes("c1", "plots/a.png", b"png")
                write_bytes("c1", "plots/b.png", b"png")
                note = artifact_carryover_note("c1", "Kenya rain")

        self.assertTrue(note.startswith('This chat has been started with 2 files from the chat "Kenya rain".'))
        self.assertIn("explore these files before downloading anything again", note)
        self.assertIn("- `plots/` (directory)", note)
        self.assertIn("- `plots/a.png` (image) made by chirps-fetch → plot", note)
        self.assertIn("- `plots/b.png` (image)\n", note + "\n")
        self.assertEqual(provenance.call_count, 1)
        self.assertNotIn("intermediate_results/`", note)

    def test_sandbox_without_files_says_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("open_webui.utils.artifacts.ARTIFACTS_DIR", Path(tmp) / "artifacts"):
                create_folder("c1", "empty")
                self.assertEqual(
                    artifact_carryover_note("c1", "Empty"),
                    'This chat has been started from the chat "Empty". It has no files from that chat.',
                )


class CopySandboxTest(unittest.TestCase):
    def test_copies_visible_files_and_zarr_dotfiles_not_root_dotdirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            with patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts), patch(
                "open_webui.utils.artifacts.shutil.which", return_value=None
            ):
                src = artifacts / "src"
                (src / "plots").mkdir(parents=True)
                (src / "plots" / "map.png").write_bytes(b"png")
                (src / "data.zarr").mkdir()
                (src / "data.zarr" / ".zgroup").write_text("{}")
                (src / ".local").mkdir()
                (src / ".local" / "secret").write_text("nope")
                copy_sandbox("src", "dest")
                dest = artifacts / "dest"
                self.assertEqual((dest / "plots" / "map.png").read_bytes(), b"png")
                self.assertEqual((dest / "data.zarr" / ".zgroup").read_text(), "{}")
                self.assertFalse((dest / ".local").exists())
                self.assertEqual(artifact_copy_state("dest"), "done")
                self.assertEqual(sorted(p.name for p in dest.iterdir()), ["data.zarr", "intermediate_results", "plots"])

    def _sandbox_with_results(self, artifacts: Path) -> Path:
        src = artifacts / "src"
        (src / "intermediate_results").mkdir(parents=True)
        (src / "intermediate_results" / "run.nc").write_bytes(b"nc")
        (src / "map.png").write_bytes(b"png")
        (src / ".cache").mkdir()
        return src

    @staticmethod
    def _fake_clone(cmd, **kwargs):
        if cmd[1] == "rmr":
            shutil.rmtree(cmd[-1], ignore_errors=True)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        src, dest = Path(cmd[-2]), Path(cmd[-1])
        if dest.exists():
            return subprocess.CompletedProcess(cmd, 1, "", "clone failed: file exists")
        if src.is_dir():
            shutil.copytree(src, dest)
        else:
            shutil.copy(src, dest)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def test_clones_with_32_threads_into_staging_then_moves_into_place(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            with patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts):
                self._sandbox_with_results(artifacts)
                with patch("open_webui.utils.artifacts.shutil.which", return_value="/usr/local/bin/juicefs"), patch(
                    "open_webui.utils.artifacts.subprocess.run", side_effect=self._fake_clone
                ) as run, patch("open_webui.utils.artifacts._copy_sandbox_entry") as plain_copy:
                    copy_sandbox("src", "dest")

                clones = [c.args[0] for c in run.call_args_list if c.args[0][1] == "clone"]
                self.assertEqual({tuple(c[:5]) for c in clones}, {("juicefs", "clone", "--preserve", "--threads", "32")})
                # The new chat's own intermediate_results never blocks the clone.
                self.assertTrue(all(".artifact-copy-staging" in c[-1] for c in clones))
                plain_copy.assert_not_called()
                dest = artifacts / "dest"
                self.assertEqual((dest / "intermediate_results" / "run.nc").read_bytes(), b"nc")
                self.assertEqual((dest / "map.png").read_bytes(), b"png")
                self.assertFalse((dest / ".artifact-copy-staging").exists())
                self.assertEqual(artifact_copy_state("dest"), "done")

    def test_small_chat_falls_back_to_plain_copy_when_juicefs_clone_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            with patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts):
                self._sandbox_with_results(artifacts)

                def failed_clone(cmd, **kwargs):
                    if cmd[1] == "clone":
                        Path(cmd[-1]).mkdir()  # partial output a failed clone may leave
                        (Path(cmd[-1]) / "partial").write_bytes(b"x")
                        return subprocess.CompletedProcess(cmd, 1, "", "not a JuiceFS mount")
                    return self._fake_clone(cmd)

                with patch("open_webui.utils.artifacts.shutil.which", return_value="/usr/local/bin/juicefs"), patch(
                    "open_webui.utils.artifacts.subprocess.run", side_effect=failed_clone
                ):
                    copy_sandbox("src", "dest")

                dest = artifacts / "dest"
                self.assertEqual((dest / "map.png").read_bytes(), b"png")
                self.assertEqual((dest / "intermediate_results" / "run.nc").read_bytes(), b"nc")
                self.assertFalse((dest / "intermediate_results" / "partial").exists())
                self.assertFalse((dest / ".cache").exists())
                self.assertEqual(artifact_copy_state("dest"), "done")

    def test_large_chat_is_not_plain_copied_when_juicefs_clone_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            with patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts), patch(
                "open_webui.utils.artifacts.PLAIN_COPY_MAX_FILES", 1
            ):
                self._sandbox_with_results(artifacts)

                def failed_clone(cmd, **kwargs):
                    if cmd[1] == "clone":
                        return subprocess.CompletedProcess(cmd, 1, "", "clone failed")
                    return self._fake_clone(cmd)

                with patch("open_webui.utils.artifacts.shutil.which", return_value="/usr/local/bin/juicefs"), patch(
                    "open_webui.utils.artifacts.subprocess.run", side_effect=failed_clone
                ), patch("open_webui.utils.artifacts._copy_sandbox_entry") as plain_copy:
                    with self.assertRaises(SandboxCopyError):
                        copy_sandbox("src", "dest")

                plain_copy.assert_not_called()
                dest = artifacts / "dest"
                self.assertEqual(artifact_copy_state("dest"), "failed")
                self.assertFalse((dest / ".artifact-copy-staging").exists())
                self.assertFalse((dest / "map.png").exists())

    def test_large_chat_without_juicefs_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            with patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts), patch(
                "open_webui.utils.artifacts.PLAIN_COPY_MAX_BYTES", 2
            ), patch("open_webui.utils.artifacts.shutil.which", return_value=None):
                self._sandbox_with_results(artifacts)
                with self.assertRaises(SandboxCopyError):
                    copy_sandbox("src", "dest")
                self.assertEqual(artifact_copy_state("dest"), "failed")

    def test_clone_that_runs_past_the_time_limit_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            with patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts):
                self._sandbox_with_results(artifacts)

                def slow_clone(cmd, **kwargs):
                    if cmd[1] == "clone":
                        self.assertLessEqual(kwargs["timeout"], 180)
                        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
                    return self._fake_clone(cmd)

                with patch("open_webui.utils.artifacts.shutil.which", return_value="/usr/local/bin/juicefs"), patch(
                    "open_webui.utils.artifacts.subprocess.run", side_effect=slow_clone
                ):
                    with self.assertRaises(SandboxCopyError):
                        copy_sandbox("src", "dest")
                self.assertEqual(artifact_copy_state("dest"), "failed")


class DeleteSandboxTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.artifacts = Path(tmp.name) / "artifacts"
        patcher = patch("open_webui.utils.artifacts.ARTIFACTS_DIR", self.artifacts)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.chat = self.artifacts / "chat"
        (self.chat / "plots").mkdir(parents=True)
        for name in ("a.png", "b.png", "c.png"):
            (self.chat / "plots" / name).write_bytes(b"png")
        self.trash = self.artifacts.resolve() / ".trash"

    def days_from_now(self, days: float):
        """Run empty_trash as if this many days had passed."""
        return patch("open_webui.utils.artifacts.time.time", return_value=time.time() + days * 86400)

    def test_delete_moves_the_files_to_the_trash_under_their_name(self):
        self.assertTrue(delete_sandbox("chat"))
        self.assertFalse(self.chat.exists())
        self.assertTrue((self.trash / "chat" / "plots" / "a.png").exists())

    def test_the_trash_is_emptied_after_seven_days_with_juicefs_rmr(self):
        delete_sandbox("chat")
        with patch("open_webui.utils.artifacts.shutil.which", return_value="/usr/local/bin/juicefs"), patch(
            "open_webui.utils.artifacts.subprocess.run", side_effect=CopySandboxTest._fake_clone
        ) as run:
            with self.days_from_now(6.9):
                self.assertEqual(empty_trash(), 0)
            self.assertTrue((self.trash / "chat").exists())
            with self.days_from_now(7.1):
                self.assertEqual(empty_trash(), 1)
        self.assertFalse((self.trash / "chat").exists())
        self.assertEqual(
            run.call_args.args[0], ["juicefs", "rmr", "--threads", "50", str(self.trash / "chat")]
        )

    def test_without_juicefs_only_a_small_folder_is_emptied(self):
        delete_sandbox("chat")
        old = self.trash / "chat"
        with patch("open_webui.utils.artifacts.shutil.which", return_value=None), patch(
            "open_webui.utils.artifacts.PLAIN_COPY_MAX_FILES", 2
        ), self.days_from_now(8):
            self.assertEqual(empty_trash(), 0)
            self.assertTrue((old / "plots" / "a.png").exists())

            (old / "plots" / "b.png").unlink()
            self.assertEqual(empty_trash(), 1)
            self.assertFalse(old.exists())


class SandboxTreeSizeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "store"
        (self.folder / "0").mkdir(parents=True)
        (self.folder / "0" / "a").write_bytes(b"x" * 10)
        (self.folder / "b").write_bytes(b"x" * 5)

    def juicefs(self, **result):
        """Pretend juicefs is installed and its summary returns this."""
        done = subprocess.CompletedProcess([], result.pop("returncode", 0), **result)
        return patch(
            "open_webui.utils.artifacts.shutil.which", return_value="/usr/local/bin/juicefs"
        ), patch("open_webui.utils.artifacts.subprocess.run", return_value=done)

    def test_juicefs_summary_sizes_a_folder(self):
        which, run = self.juicefs(stdout="PATH,SIZE,DIRS,FILES\n/,48615092224,46835,97821\n", stderr="")
        with which, run as mock_run:
            self.assertEqual(sandbox_tree_size(self.folder), 48615092224)
        self.assertEqual(
            mock_run.call_args.args[0],
            ["juicefs", "summary", "--depth", "0", "--csv", str(self.folder)],
        )

    def test_a_failed_summary_falls_back_to_a_walk(self):
        which, run = self.juicefs(returncode=1, stdout="", stderr="open controller")
        with which, run:
            self.assertEqual(sandbox_tree_size(self.folder), 15)

    def test_without_juicefs_a_folder_over_the_file_limit_is_not_sized(self):
        with patch("open_webui.utils.artifacts.shutil.which", return_value=None):
            self.assertEqual(sandbox_tree_size(self.folder), 15)
            with patch("open_webui.utils.artifacts.SIZE_WALK_MAX_FILES", 1):
                with self.assertRaises(TooManyFilesToSize):
                    sandbox_tree_size(self.folder)


class ArtifactCopyStateTest(unittest.TestCase):
    def test_marker_states(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            with patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts):
                self.assertEqual(artifact_copy_state("c1"), "done")
                mark_copy_started("c1")
                self.assertEqual(artifact_copy_state("c1"), "copying")
                marker = artifacts / "c1" / ".artifact-copy"
                # A copy that outlived the time limit died with its process.
                marker.write_text(json.dumps({"state": "copying", "started": time.time() - 211}))
                self.assertEqual(artifact_copy_state("c1"), "failed")
                marker.write_text(json.dumps({"state": "failed", "started": time.time()}))
                self.assertEqual(artifact_copy_state("c1"), "failed")
                # The marker never shows in the file list.
                self.assertFalse(any(e["path"].startswith(".") for e in list_artifacts("c1")))


class ArchiveRoundTripTest(unittest.TestCase):
    def test_packs_file_and_zarr_tree_including_dotfiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            chat_id = "chat-1"
            with patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts):
                root = artifacts / chat_id
                (root / "intermediate_results").mkdir(parents=True)
                (root / "notes.csv").write_text("a,b\n1,2\n")
                zarr = root / "kenya.zarr"
                zarr.mkdir()
                (zarr / ".zgroup").write_text('{"zarr_format":2}')
                (zarr / "precip").mkdir()
                (zarr / "precip" / ".zarray").write_text("{}")
                (zarr / "precip" / "0").write_bytes(b"chunk")

                data = pack_sandbox_archive(
                    chat_id, ["notes.csv", "kenya.zarr"]
                )
                names = tarfile.open(fileobj=__import__("io").BytesIO(data), mode="r:gz")
                members = set(names.getnames())
                names.close()
                self.assertIn("notes.csv", members)
                self.assertIn("kenya.zarr/.zgroup", members)
                self.assertIn("kenya.zarr/precip/.zarray", members)
                self.assertIn("kenya.zarr/precip/0", members)

    def test_extract_writes_into_sandbox_and_blocks_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            chat_id = "chat-1"
            with patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts):
                (artifacts / chat_id / "intermediate_results").mkdir(parents=True)

                import io

                buf = io.BytesIO()
                with tarfile.open(fileobj=buf, mode="w:gz") as tar:
                    info = tarfile.TarInfo(name="out/result.txt")
                    payload = b"hello"
                    info.size = len(payload)
                    tar.addfile(info, io.BytesIO(payload))
                    evil = tarfile.TarInfo(name="../pwned.txt")
                    payload_evil = b"no"
                    evil.size = len(payload_evil)
                    tar.addfile(evil, io.BytesIO(payload_evil))
                raw = buf.getvalue()

                with self.assertRaises(ValueError):
                    extract_sandbox_archive(chat_id, raw)

                # valid-only archive
                buf = io.BytesIO()
                with tarfile.open(fileobj=buf, mode="w:gz") as tar:
                    info = tarfile.TarInfo(name="out/result.txt")
                    payload = b"hello"
                    info.size = len(payload)
                    tar.addfile(info, io.BytesIO(payload))
                written = extract_sandbox_archive(chat_id, buf.getvalue())
                self.assertEqual(written, ["out/result.txt"])
                dest = artifacts / chat_id / "out" / "result.txt"
                self.assertEqual(dest.read_bytes(), b"hello")

    def test_extract_strips_provenance_from_zarr_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            chat_id = "chat-1"
            with patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts):
                (artifacts / chat_id / "intermediate_results").mkdir(parents=True)
                import io

                zattrs = {
                    "weather_skills_history": [{"skill": "plot"}],
                    "rhiza_history_alpha": [{"skill": "reduce"}],
                    "keep": 1,
                }
                buf = io.BytesIO()
                with tarfile.open(fileobj=buf, mode="w:gz") as tar:
                    info = tarfile.TarInfo(name="out/demo.zarr/.zattrs")
                    payload = json_bytes(zattrs)
                    info.size = len(payload)
                    tar.addfile(info, io.BytesIO(payload))
                extract_sandbox_archive(chat_id, buf.getvalue())
                saved = json.loads(
                    (artifacts / chat_id / "out" / "demo.zarr" / ".zattrs").read_text()
                )
                self.assertNotIn("weather_skills_history", saved)
                self.assertNotIn("rhiza_history_alpha", saved)
                self.assertEqual(saved["keep"], 1)

    def test_extract_strips_provenance_text_chunks_from_png(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            chat_id = "chat-1"
            with patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts):
                (artifacts / chat_id / "intermediate_results").mkdir(parents=True)
                import io
                from open_webui.utils.artifacts import read_png_text_chunks

                png = minimal_png_with_text(
                    {
                        "weather_skills_history": '[{"skill":"plot"}]',
                        "note": "keep me",
                    }
                )
                buf = io.BytesIO()
                with tarfile.open(fileobj=buf, mode="w:gz") as tar:
                    info = tarfile.TarInfo(name="plots/out.png")
                    info.size = len(png)
                    tar.addfile(info, io.BytesIO(png))
                extract_sandbox_archive(chat_id, buf.getvalue())
                saved_path = artifacts / chat_id / "plots" / "out.png"
                texts = read_png_text_chunks(saved_path)
                self.assertNotIn("weather_skills_history", texts)
                self.assertEqual(texts.get("note"), "keep me")

    def test_missing_input_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            with patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts):
                (artifacts / "c" / "intermediate_results").mkdir(parents=True)
                with self.assertRaises(FileNotFoundError):
                    pack_sandbox_archive("c", ["missing.csv"])

    def test_zip_packs_file_and_zarr_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            chat_id = "chat-zip"
            with patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts):
                root = artifacts / chat_id
                (root / "intermediate_results").mkdir(parents=True)
                (root / "notes.csv").write_text("a,b\n1,2\n")
                zarr = root / "kenya.zarr"
                zarr.mkdir()
                (zarr / ".zgroup").write_text('{"zarr_format":2}')

                data = pack_sandbox_zip(chat_id, ["notes.csv", "kenya.zarr"])
                with zipfile.ZipFile(__import__("io").BytesIO(data)) as zf:
                    members = set(zf.namelist())
                self.assertIn("notes.csv", members)
                self.assertIn("kenya.zarr/.zgroup", members)

    def test_zip_names_entries_by_the_items_own_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            chat_id = "chat-zip-nested"
            with patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts):
                root = artifacts / chat_id
                for folder in ("western_kenya", "eastern_kenya"):
                    zarr = root / folder / "wn2.zarr"
                    zarr.mkdir(parents=True)
                    (zarr / "zarr.json").write_text("{}")

                def members(paths):
                    data = pack_sandbox_zip(chat_id, paths)
                    with zipfile.ZipFile(__import__("io").BytesIO(data)) as zf:
                        return sorted(zf.namelist())

                self.assertEqual(members(["western_kenya/wn2.zarr"]), ["wn2.zarr/zarr.json"])
                # Two items with one name keep their paths, so neither overwrites the other.
                self.assertEqual(
                    members(["western_kenya/wn2.zarr", "eastern_kenya/wn2.zarr"]),
                    ["eastern_kenya/wn2.zarr/zarr.json", "western_kenya/wn2.zarr/zarr.json"],
                )


class CopyUploadIntoSandboxTest(unittest.TestCase):
    def test_writes_basename_at_sandbox_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            with patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts):
                rel = copy_upload_into_chat_sandbox(
                    "chat-up", "../secret/notes.csv", b"a,b\n"
                )
                self.assertEqual(rel, "notes.csv")
                dest = artifacts / "chat-up" / "notes.csv"
                self.assertTrue(dest.is_file())
                self.assertEqual(dest.read_bytes(), b"a,b\n")


class SandboxWriterOwnTest(unittest.TestCase):
    def test_write_bytes_is_group_writable(self):
        import stat

        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            with patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts):
                dest = write_bytes("chat-1", "notes.csv", b"a,b\n")
                mode = stat.S_IMODE(dest.stat().st_mode)
                self.assertTrue(mode & stat.S_IWGRP, f"not group-writable: {oct(mode)}")
                self.assertEqual(mode, SANDBOX_FILE_MODE)

    def test_writers_chown_to_runner_uid(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            with patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts), patch(
                "open_webui.utils.artifacts.os.chown"
            ) as chown:
                write_bytes("chat-1", "notes.csv", b"a")
                create_folder("chat-1", "plots/weekly")
        owned = {Path(call.args[0]) for call in chown.call_args_list}
        uids = {call.args[1] for call in chown.call_args_list}
        self.assertTrue(any(path.name == "notes.csv" for path in owned))
        self.assertTrue(any(path.name == "weekly" for path in owned))
        self.assertEqual(uids, {SANDBOX_OWNER_UID})


def json_bytes(payload: dict) -> bytes:
    return json.dumps(payload).encode("utf-8")


def minimal_png_with_text(texts: dict[str, str]) -> bytes:
    png_sig = b"\x89PNG\r\n\x1a\n"

    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(kind)
        crc = zlib.crc32(data, crc) & 0xFFFFFFFF
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", crc)
        )

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\x00\x00\x00")
    out = bytearray(png_sig)
    out.extend(chunk(b"IHDR", ihdr))
    for key, value in texts.items():
        out.extend(chunk(b"tEXt", key.encode("latin-1") + b"\x00" + value.encode("latin-1")))
    out.extend(chunk(b"IDAT", idat))
    out.extend(chunk(b"IEND", b""))
    return bytes(out)


class ContentDownloadTest(unittest.IsolatedAsyncioTestCase):
    async def test_zarr_store_downloads_as_zip(self):
        import io
        from unittest.mock import MagicMock

        from open_webui.routers.artifacts import get_artifact_content

        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp) / "artifacts"
            chat_id = "chat-zarr"
            with (
                patch("open_webui.utils.artifacts.ARTIFACTS_DIR", artifacts),
                patch("open_webui.routers.artifacts.require_chat_files_read"),
            ):
                root = artifacts / chat_id
                (root / "intermediate_results").mkdir(parents=True)
                zarr = root / "gambia_imerg_last_week.zarr"
                zarr.mkdir()
                (zarr / ".zgroup").write_text("{}")
                (zarr / "precip").mkdir()
                (zarr / "precip" / ".zarray").write_text("{}")

                resp = get_artifact_content(
                    chat_id, "gambia_imerg_last_week.zarr", request=MagicMock(), user=MagicMock()
                )
                self.assertEqual(resp.media_type, "application/zip")
                self.assertIn(
                    "gambia_imerg_last_week.zarr.zip",
                    resp.headers["content-disposition"],
                )
                chunks = [chunk async for chunk in resp.body_iterator]
                data = b"".join(chunks)
                with zipfile.ZipFile(io.BytesIO(data)) as zf:
                    members = set(zf.namelist())
                self.assertIn("gambia_imerg_last_week.zarr/.zgroup", members)
                self.assertIn("gambia_imerg_last_week.zarr/precip/.zarray", members)


if __name__ == "__main__":
    unittest.main()
