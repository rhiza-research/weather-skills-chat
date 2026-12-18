"""Artifact routes: column-only access checks, sync handlers in the threadpool, no Zarr views."""

from __future__ import annotations

import asyncio
import inspect
import io
import json
import os
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import FastAPI, HTTPException, Response
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from starlette.exceptions import HTTPException as StarletteHTTPException

from open_webui.models.chats import ChatAccessRow
from open_webui.routers import artifacts as artifacts_router
from open_webui.utils.artifacts import list_artifacts
from open_webui.utils.auth import get_verified_user

CHAT = "chat-r"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


class ArtifactRoutesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.artifacts = Path(self.tmp.name) / "artifacts"
        root = self.artifacts / CHAT
        (root / "plots").mkdir(parents=True)
        (root / "plots" / "map.html").write_text("<html></html>")
        (root / "notes.csv").write_text("a,b\n")
        (root / "plots" / "map.png").write_bytes(PNG)
        (root / "old.zarrview.json").write_text('{"type": "zarr_view", "zarr": "x.zarr"}')
        self.chats = MagicMock()
        self.chats.is_live_share.return_value = False
        self.chats.get_chat_access_row.return_value = ChatAccessRow(
            id=CHAT, user_id="u1", organization_id="u1", visibility="private"
        )
        self.patches = [
            patch("open_webui.utils.artifacts.ARTIFACTS_DIR", self.artifacts),
            patch("open_webui.utils.organizations.Chats", self.chats),
        ]
        for p in self.patches:
            p.start()
        app = FastAPI()
        app.include_router(artifacts_router.router, prefix="/api/v1/chats")
        app.dependency_overrides[get_verified_user] = lambda: MagicMock(id="u1")
        app.dependency_overrides[artifacts_router.file_read_access] = lambda: None
        for exc in (StarletteHTTPException, RequestValidationError):
            app.add_exception_handler(exc, artifacts_router.artifact_link_exception_handler)
        self.app = app
        self.client = TestClient(app)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def url(self, rest: str) -> str:
        return f"/api/v1/chats/{CHAT}/artifacts{rest}"

    def test_access_checks_read_only_the_access_columns(self):
        self.assertEqual(self.client.get(self.url("/content?path=notes.csv")).status_code, 200)
        self.assertEqual(self.client.get(self.url("")).status_code, 200)
        self.chats.get_chat_access_row.assert_called_with(CHAT)
        self.chats.get_chat_by_id.assert_not_called()

    def test_another_users_private_chat_is_refused(self):
        self.chats.get_chat_access_row.return_value = ChatAccessRow(
            id=CHAT, user_id="someone-else", organization_id="someone-else", visibility="private"
        )
        with patch("open_webui.utils.organizations.is_member", return_value=False):
            res = self.client.get(self.url("/content?path=notes.csv"))
        self.assertEqual(res.status_code, 401)

    def test_a_dead_or_malformed_artifact_link_opened_in_a_tab_goes_to_the_app(self):
        tab = {"sec-fetch-dest": "document"}
        get = lambda path, headers: self.client.get(
            self.url(path), headers=headers, follow_redirects=False
        )
        for path, plain in (
            ("/content?path=gone.png", 404),
            ("/view/plots/gone.html", 404),
            ("/content?path=../escape", 400),
            ("/content", 422),
            ("/view/notes.csv", 415),
        ):
            res = get(path, tab)
            self.assertEqual(res.status_code, 303, path)
            self.assertEqual(res.headers["location"], artifacts_router.MISSING_ARTIFACT_REDIRECT)
            # Fetches and iframes keep the plain error.
            self.assertEqual(get(path, {"sec-fetch-dest": "iframe"}).status_code, plain, path)
        # Other routes are left alone.
        self.assertEqual(get("/archive?path=gone", tab).status_code, 404)
        # A chat the user cannot read looks the same as a missing one.
        self.chats.get_chat_access_row.return_value = None
        self.assertEqual(get("/content?path=notes.csv", tab).status_code, 303)

    def test_a_signed_out_tab_goes_to_sign_in_and_back(self):
        for detail in ("Not authenticated", "Invalid token"):

            def signed_out():
                raise HTTPException(status_code=401, detail=detail)

            self.app.dependency_overrides[get_verified_user] = signed_out
            get = lambda dest: self.client.get(
                # Encoded the way a copied link is.
                self.url("/content?path=plots%2Fmap.png"),
                headers={"sec-fetch-dest": dest},
                follow_redirects=False,
            )
            res = get("document")
            self.assertEqual(res.status_code, 303, detail)
            self.assertEqual(
                res.headers["location"],
                f"/auth?redirect=%2Fapi%2Fv1%2Fchats%2F{CHAT}%2Fartifacts%2Fcontent"
                "%3Fpath%3Dplots%252Fmap.png&sign-in-required=1",
            )
            self.assertEqual(get("iframe").status_code, 401)

    def test_handlers_that_await_nothing_are_plain_functions(self):
        for handler in (
            artifacts_router.get_artifact_content,
            artifacts_router.view_html_artifact,
            artifacts_router.get_artifact_archive,
            artifacts_router.get_artifact_size,
            artifacts_router.read_artifact_file,
            artifacts_router.file_read_access,
        ):
            self.assertFalse(inspect.iscoroutinefunction(handler), handler.__name__)

    def test_provenance_is_encoded_in_the_handler_not_on_the_event_loop(self):
        # A Response skips FastAPI's jsonable_encoder, which runs on the event loop.
        payload = {"crumbs": ["plot"], "branches": [{"steps": [{"skill": "plot"}]}]}
        with patch.object(artifacts_router, "artifact_provenance", return_value=payload):
            res = artifacts_router.get_artifact_provenance(CHAT, "plots/map.png", user=MagicMock(id="u1"))
            self.assertIsInstance(res, Response)
            self.assertEqual(json.loads(res.body), payload)
            self.assertEqual(self.client.get(self.url("/provenance?path=plots/map.png")).json(), payload)

    def test_provenance_crumbs_query_asks_for_crumbs_only(self):
        with patch.object(artifacts_router, "artifact_provenance", return_value={"crumbs": ["plot"]}) as read:
            res = self.client.get(self.url("/provenance?path=plots/map.png&crumbs=true"))
        self.assertEqual(res.json(), {"crumbs": ["plot"]})
        read.assert_called_once_with(CHAT, "plots/map.png", crumbs_only=True)

    def test_provenance_that_is_not_json_still_fails(self):
        with patch.object(artifacts_router, "artifact_provenance", return_value={"x": float("nan")}):
            with self.assertRaises(ValueError):
                artifacts_router.get_artifact_provenance(CHAT, "plots/map.png", user=MagicMock(id="u1"))

    def test_no_route_opens_a_zarr_store(self):
        from open_webui.routers import shares as shares_router

        paths = [r.path for r in (*artifacts_router.router.routes, *shares_router.router.routes)]
        self.assertFalse([p for p in paths if "zarr" in p])

    def test_downloads_still_work(self):
        res = self.client.get(self.url("/content?path=notes.csv"))
        self.assertEqual(res.content, b"a,b\n")
        res = self.client.get(self.url("/content?path=plots"))
        self.assertEqual(res.headers["content-type"], "application/zip")
        res = self.client.get(self.url("/archive?path=plots&format=tar.gz"))
        self.assertEqual(res.status_code, 200)
        res = self.client.get(self.url("/view/plots/map.html"))
        self.assertEqual(res.status_code, 200)

    def test_folders_zip_in_a_child_process_without_symlinks(self):
        root = self.artifacts / CHAT
        (root / "plots" / "k.zarr").mkdir()
        (root / "plots" / "k.zarr" / ".zgroup").write_text("{}")
        (root / "plots" / "leak").symlink_to(root / "notes.csv")
        for url in ("/content?path=plots", "/archive?path=plots&format=zip"):
            res = self.client.get(self.url(url))
            self.assertEqual(res.status_code, 200)
            self.assertIn('filename="plots.zip"', res.headers["content-disposition"])
            with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
                self.assertEqual(
                    sorted(zf.namelist()),
                    ["plots/k.zarr/.zgroup", "plots/map.html", "plots/map.png"],
                )
                self.assertEqual(zf.read("plots/map.png"), PNG)
        # Text is deflated; data that does not shrink is stored as is.
        (root / "plots" / "table.csv").write_text("2024-01-01,1.5\n" * 10_000)
        (root / "plots" / "chunk").write_bytes(os.urandom(100_000))
        res = self.client.get(self.url("/content?path=plots"))
        with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
            kinds = {i.filename: i.compress_type for i in zf.infolist()}
            self.assertEqual(kinds["plots/table.csv"], zipfile.ZIP_DEFLATED)
            self.assertEqual(kinds["plots/chunk"], zipfile.ZIP_STORED)
            self.assertIsNone(zf.testzip())
        res = self.client.get(self.url("/archive?path=missing&format=zip"))
        self.assertEqual(res.status_code, 404)

    def test_a_nested_folder_zips_under_its_own_name(self):
        root = self.artifacts / CHAT
        (root / "plots" / "k.zarr").mkdir()
        (root / "plots" / "k.zarr" / "zarr.json").write_text("{}")
        (root / "k.zarr").mkdir()
        (root / "k.zarr" / "zarr.json").write_text("{}")

        def members(url):
            res = self.client.get(self.url(url))
            self.assertEqual(res.status_code, 200)
            with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
                return sorted(zf.namelist())

        for url in ("/content?path=plots/k.zarr", "/archive?path=plots/k.zarr&format=zip"):
            self.assertEqual(members(url), ["k.zarr/zarr.json"])
        self.assertEqual(
            members("/archive?path=plots/k.zarr&path=k.zarr&format=zip"),
            ["k.zarr/zarr.json", "plots/k.zarr/zarr.json"],
        )

    def test_size_totals_a_folder(self):
        res = self.client.get(self.url("/size?path=plots"))
        self.assertEqual(res.json(), {"size": len("<html></html>") + len(PNG)})
        self.assertEqual(self.client.get(self.url("/size?path=nope")).status_code, 404)

    def test_size_is_null_for_a_folder_too_large_to_size(self):
        with patch("open_webui.utils.artifacts.shutil.which", return_value=None), patch(
            "open_webui.utils.artifacts.SIZE_WALK_MAX_FILES", 1
        ):
            res = self.client.get(self.url("/size?path=plots"))
        self.assertEqual(res.json(), {"size": None})

    def test_unchanged_file_answers_304_without_a_body(self):
        first = self.client.get(self.url("/content?path=plots/map.png"))
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.content, PNG)
        self.assertEqual(first.headers["cache-control"], "private, no-cache")
        # A copied image link shows the image, sandboxed so an SVG's scripts can't run.
        self.assertTrue(first.headers["content-disposition"].startswith("inline"))
        self.assertEqual(first.headers["content-security-policy"], "sandbox")
        other = self.client.get(self.url("/content?path=notes.csv"))
        self.assertTrue(other.headers["content-disposition"].startswith("attachment"))
        etag = first.headers["etag"]
        again = self.client.get(
            self.url("/content?path=plots/map.png"), headers={"If-None-Match": etag}
        )
        self.assertEqual(again.status_code, 304)
        self.assertEqual(again.content, b"")
        self.assertEqual(again.headers["etag"], etag)
        self.assertEqual(again.headers["cache-control"], "private, no-cache")
        since = self.client.get(
            self.url("/content?path=plots/map.png"),
            headers={"If-Modified-Since": first.headers["last-modified"]},
        )
        self.assertEqual(since.status_code, 304)

    def test_a_preview_is_the_original_until_its_avif_copy_is_made(self):
        from types import SimpleNamespace

        from PIL import Image

        from open_webui.utils import artifacts as artifacts_utils

        out = io.BytesIO()
        Image.new("RGB", (2000, 1000), (200, 40, 40)).save(out, format="PNG")
        (self.artifacts / CHAT / "plots" / "chart.png").write_bytes(out.getvalue())
        made = []
        url = self.url("/content?path=plots/chart.png&preview=1")
        avif = {"accept": "image/avif,image/*"}
        with patch.object(
            artifacts_utils, "_preview_pool", SimpleNamespace(submit=lambda *a: made.append(a))
        ):
            first = self.client.get(url, headers=avif)
            self.assertEqual(first.headers["content-type"], "image/png")
            self.assertEqual(first.headers["vary"], "Accept")
            self.assertEqual(len(made), 1)
            artifacts_utils._make_preview(*made[0][1:])
            # Kept with the chat's files, where deploys do not clear it.
            self.assertEqual(made[0][2].parent, self.artifacts.resolve() / CHAT / ".previews")
            # The browser's PNG is stale once the copy exists.
            res = self.client.get(url, headers={**avif, "If-None-Match": first.headers["etag"]})
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.headers["content-type"], "image/avif")
            self.assertIn("chart.avif", res.headers["content-disposition"])
            self.assertEqual(Image.open(io.BytesIO(res.content)).size, (1280, 640))
            again = self.client.get(url, headers={**avif, "If-None-Match": res.headers["etag"]})
            self.assertEqual(again.status_code, 304)
            # Without AVIF support, and for downloads, the original.
            self.assertEqual(self.client.get(url, headers={"accept": "*/*"}).content, out.getvalue())
            self.assertEqual(
                self.client.get(self.url("/content?path=plots/chart.png"), headers=avif).content,
                out.getvalue(),
            )

    def test_a_rotated_photo_preview_is_upright_and_only_its_width_capped(self):
        from PIL import Image

        from open_webui.utils.artifacts import _make_preview

        exif = Image.Exif()
        exif[0x0112] = 6  # stored sideways
        photo = self.artifacts / CHAT / "photo.jpg"
        Image.new("RGB", (400, 200), "blue").save(photo, exif=exif.tobytes())
        out = Path(self.tmp.name) / "photo.avif"
        _make_preview(photo, out)
        self.assertEqual(Image.open(out).size, (200, 400))

    def test_the_listing_gives_images_their_upright_size(self):
        from PIL import Image

        exif = Image.Exif()
        exif[0x0112] = 6  # stored sideways
        Image.new("RGB", (400, 200)).save(self.artifacts / CHAT / "photo.jpg", exif=exif.tobytes())
        items = {i["path"]: i for i in list_artifacts(CHAT)}
        self.assertEqual((items["photo.jpg"]["width"], items["photo.jpg"]["height"]), (200, 400))
        self.assertNotIn("width", items["plots/map.png"])  # not a readable image

    def test_copies_of_deleted_or_rewritten_images_are_removed(self):
        from open_webui.utils.artifacts import _preview_path, file_etag

        target = self.artifacts.resolve() / CHAT / "plots" / "map.png"
        copy = _preview_path(target, file_etag(target.stat()))
        stale = copy.with_name("0" * 32 + "-old.avif")
        copy.parent.mkdir()
        copy.write_bytes(b"avif")
        stale.write_bytes(b"avif")
        with patch("open_webui.utils.artifacts.image_preview") as make:
            listed = {i["path"] for i in list_artifacts(CHAT)}
            make.assert_not_called()  # copies are made on first view
            self.assertNotIn(".previews", listed)
            self.assertTrue(copy.exists())
            self.assertFalse(stale.exists())
            # Only a listing of the whole sandbox sees every image.
            target.unlink()
            list_artifacts(CHAT, path="plots")
            self.assertTrue(copy.exists())
            list_artifacts(CHAT)
            self.assertFalse(copy.exists())

    def test_a_rewritten_file_gets_a_new_etag(self):
        import os

        etag = self.client.get(self.url("/content?path=plots/map.png")).headers["etag"]
        target = self.artifacts / CHAT / "plots" / "map.png"
        target.write_bytes(PNG + b"new")
        os.utime(target, (target.stat().st_atime, target.stat().st_mtime + 5))
        res = self.client.get(
            self.url("/content?path=plots/map.png"), headers={"If-None-Match": etag}
        )
        self.assertEqual(res.status_code, 200)
        self.assertNotEqual(res.headers["etag"], etag)
        self.assertEqual(res.content, PNG + b"new")

    def test_archive_upload_extracts_off_the_loop(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            data = b"x,y\n"
            info = tarfile.TarInfo("out/result.csv")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        threads = []
        real_extract = artifacts_router.extract_sandbox_archive

        def extract(*args):
            import threading

            threads.append(threading.current_thread())
            return real_extract(*args)

        with patch.object(artifacts_router, "extract_sandbox_archive", extract), patch(
            "open_webui.utils.chat_realtime.schedule_artifacts"
        ):
            res = self.client.post(
                self.url("/archive"), files={"file": ("out.tar.gz", buf.getvalue())}
            )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["written"], ["out/result.csv"])
        self.assertEqual(len(threads), 1)
        self.assertNotEqual(threads[0].name, "MainThread")

    def upload(self, name: str, data: bytes):
        # Stubbed whole: chat_realtime imports in a cycle when a test imports it first.
        with patch.dict("sys.modules", {"open_webui.utils.chat_realtime": MagicMock()}):
            return self.client.post(
                self.url(""), data={"path": name}, files={"file": (name, data)}
            )

    @staticmethod
    def zipped(members: dict) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for name, data in members.items():
                if isinstance(data, zipfile.ZipInfo):
                    zf.writestr(data, name)
                else:
                    zf.writestr(name, data)
        return buf.getvalue()

    def chat_root_names(self):
        from open_webui.utils.artifacts import chat_sandbox

        return sorted(p.name for p in chat_sandbox(CHAT).iterdir())

    def test_a_plain_upload_is_copied_not_read_whole(self):
        from starlette.datastructures import UploadFile

        # Past Starlette's 1 MB, so the upload sits in a temp file on disk.
        data = os.urandom(3 * 1024 * 1024 + 7)
        with patch.object(UploadFile, "read", side_effect=AssertionError("read whole")):
            res = self.upload("rain.bin", data)
        self.assertEqual(res.json(), {"path": "rain.bin"})
        self.assertEqual((self.artifacts / CHAT / "rain.bin").read_bytes(), data)

    def test_a_zarr_zip_with_one_top_folder_unpacks_as_that_folder(self):
        before = self.chat_root_names()
        data = self.zipped(
            {
                "wn2.zarr/zarr.json": "{}",
                "wn2.zarr/tp/c/0/0": b"\x00\x01",
                "__MACOSX/wn2.zarr/._zarr.json": "junk",
                "wn2.zarr/.DS_Store": "junk",
            }
        )
        res = self.upload("wn2.zarr.zip", data)
        self.assertEqual(res.json(), {"path": "wn2.zarr"})
        store = self.artifacts / CHAT / "wn2.zarr"
        self.assertEqual((store / "tp" / "c" / "0" / "0").read_bytes(), b"\x00\x01")
        self.assertFalse((store / ".DS_Store").exists())
        self.assertEqual(self.chat_root_names(), sorted([*before, "wn2.zarr"]))

    def test_loose_contents_go_in_a_folder_named_after_the_zip(self):
        data = self.zipped({"zarr.json": "{}", ".zattrs": "{}", "tp/c/0": b"\x02"})
        res = self.upload("Rain.ZARR.zip", data)
        self.assertEqual(res.json(), {"path": "Rain.ZARR"})
        store = self.artifacts / CHAT / "Rain.ZARR"
        self.assertEqual(
            sorted(p.name for p in store.iterdir()), [".zattrs", "tp", "zarr.json"]
        )

    def test_any_zip_is_unpacked_and_a_file_only_named_zip_is_refused(self):
        res = self.upload("stations.zip", self.zipped({"a.csv": "1", "sub/b.csv": "2"}))
        self.assertEqual(res.json(), {"path": "stations"})
        self.assertEqual((self.artifacts / CHAT / "stations" / "sub" / "b.csv").read_text(), "2")
        res = self.upload("Bundle.ZIP", self.zipped({"maps/m.csv": "3"}))
        self.assertEqual(res.json(), {"path": "maps"})
        before = self.chat_root_names()
        res = self.upload("report.zip", b"%PDF-1.7 a PDF renamed to .zip")
        self.assertEqual(res.status_code, 400)
        self.assertIn("could not be unpacked", res.text)
        self.assertEqual(self.chat_root_names(), before)

    def test_a_refused_zip_leaves_nothing_behind(self):
        before = self.chat_root_names()
        link = zipfile.ZipInfo("k.zarr/link")
        link.external_attr = (0o120777) << 16
        cases = {
            "escape": self.zipped({"k.zarr/zarr.json": "{}", "../../evil": "x"}),
            "corrupt": b"PK\x03\x04 not really a zip",
            "empty": self.zipped({}),
        }
        for label, data in cases.items():
            with self.subTest(label):
                self.assertEqual(self.upload("k.zarr.zip", data).status_code, 400)
                self.assertEqual(self.chat_root_names(), before)
                self.assertEqual(os.listdir(self.artifacts / ".unpack"), [])
        self.assertFalse((Path(self.tmp.name) / "evil").exists())
        # A link is skipped, not followed or written.
        res = self.upload(
            "k.zarr.zip", self.zipped({"k.zarr/zarr.json": "{}", "/etc/passwd": link})
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(os.listdir(self.artifacts / CHAT / "k.zarr"), ["zarr.json"])

    def test_limits_are_counted_while_unpacking(self):
        from open_webui.utils import archives

        data = self.zipped({"k.zarr/a": b"x" * 10, "k.zarr/b": b"y" * 10})
        with patch.object(archives, "UNPACK_MAX_BYTES", 15):
            self.assertEqual(self.upload("k.zarr.zip", data).status_code, 400)
        with patch.object(archives, "UNPACK_MAX_FILES", 1):
            self.assertEqual(self.upload("k.zarr.zip", data).status_code, 400)
        # Folders count too, whether listed or only named in a file's path.
        deep = self.zipped({"k.zarr/a/b/c/d/f": "x"})
        listed = self.zipped({"k.zarr/a/": "", "k.zarr/b/": "", "k.zarr/c/": "", "k.zarr/f": "x"})
        with patch.object(archives, "UNPACK_MAX_FILES", 4):
            self.assertEqual(self.upload("k.zarr.zip", deep).status_code, 400)
            self.assertEqual(self.upload("k.zarr.zip", listed).status_code, 400)
        self.assertFalse((self.artifacts / CHAT / "k.zarr").exists())

    def test_nothing_is_unpacked_inside_the_chat(self):
        """Code running in the chat can change the chat's folder, so a
        half-unpacked archive is never there."""
        from open_webui.utils import archives

        before = self.chat_root_names()
        seen = []

        def members(fileobj):
            for member in archives._zip_members(fileobj):
                seen.append(self.chat_root_names())
                yield member

        kind = archives.ArchiveKind(".zarr.zip", ".zip", members)
        with patch.object(archives, "UNPACKED_ARCHIVES", (kind,)):
            res = self.upload("k.zarr.zip", self.zipped({"k.zarr/a": "x", "k.zarr/b": "y"}))
        self.assertEqual(res.json(), {"path": "k.zarr"})
        self.assertEqual(seen, [before, before])

    def test_a_failed_unpack_does_not_name_server_paths(self):
        # A file and a folder of one name: the second cannot be written.
        res = self.upload("k.zarr.zip", self.zipped({"k.zarr/a": "x", "k.zarr/a/b": "y"}))
        self.assertEqual(res.status_code, 400)
        self.assertNotIn(self.tmp.name, res.text)
        self.assertNotIn(".unpack", res.text)

    def test_unpacking_is_limited_to_a_few_at_once_and_one_per_user(self):
        data = self.zipped({"k.zarr/zarr.json": "{}"})
        running = artifacts_router._unpacking
        self.addCleanup(running.clear)
        running.add("u1")
        self.assertEqual(self.upload("k.zarr.zip", data).status_code, 429)
        running.clear()
        running.update({"u2", "u3"})
        self.assertEqual(self.upload("k.zarr.zip", data).status_code, 503)
        self.assertFalse((self.artifacts / CHAT / "k.zarr").exists())
        # A plain upload is not held up, and a finished unpack frees its slot,
        # whether it was accepted or refused.
        self.assertEqual(self.upload("rain.bin", b"x").status_code, 200)
        running.clear()
        self.assertEqual(self.upload("k.zarr.zip", b"not a zip").status_code, 400)
        self.assertEqual(self.upload("k.zarr.zip", data).status_code, 200)
        self.assertEqual(running, set())

    def test_an_existing_folder_is_never_replaced(self):
        (self.artifacts / CHAT / "k.zarr").mkdir()
        (self.artifacts / CHAT / "k.zarr" / "mine").write_text("keep")
        res = self.upload("k.zarr.zip", self.zipped({"k.zarr/zarr.json": "{}"}))
        self.assertEqual(res.status_code, 409)
        self.assertEqual(os.listdir(self.artifacts / CHAT / "k.zarr"), ["mine"])

    def test_zarr_view_routes_are_gone(self):
        self.assertEqual(self.client.get(self.url("/zarr/render?view=v.json")).status_code, 404)
        self.assertIn(self.client.post(self.url("/zarr/views"), json={}).status_code, (404, 405))

    def test_old_view_files_are_listed_as_plain_files(self):
        item = {i["path"]: i for i in list_artifacts(CHAT)}["old.zarrview.json"]
        self.assertEqual(item["kind"], "file")
        self.assertNotIn("missing_zarr", item)


if __name__ == "__main__":
    unittest.main()
