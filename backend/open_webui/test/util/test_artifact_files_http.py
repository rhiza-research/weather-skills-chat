"""A chat's artifact folder served like a plain file server, so xarray can open
Zarr stores by URL."""

from __future__ import annotations

import asyncio
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from open_webui.models.chats import ChatAccessRow
from open_webui.routers import artifacts as artifacts_router

CHAT = "chat-z"
KEY = "sk-test"


def fake_current_user(request, background_tasks, auth_token):
    if auth_token is None or auth_token.credentials != KEY:
        raise HTTPException(status_code=403, detail="Not authenticated")
    return MagicMock(id="u1", role="user")


class FilesHttpBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.artifacts = Path(self.tmp.name) / "artifacts"
        self.root = self.artifacts / CHAT
        store = self.root / "out" / "f.zarr"
        (store / "precip").mkdir(parents=True)
        (store / ".zgroup").write_text('{"zarr_format": 2}')
        (store / "precip" / ".zarray").write_text("{}")
        (store / "precip" / "0.0").write_bytes(bytes(range(100)))
        (self.root / "notes.csv").write_text("a,b\n")
        (self.root / "page.html").write_text("<script>alert(1)</script>")
        (self.root / ".cache").mkdir()
        (self.root / ".cache" / "secret.txt").write_text("s")
        (self.root / ".env").write_text("s")
        (self.root / "link").symlink_to(self.root / ".cache")
        self.chats = MagicMock()
        self.chats.is_live_share.return_value = False
        self.chats.get_workspace_id.return_value = None
        self.chats.get_chat_access_row.return_value = ChatAccessRow(
            id=CHAT, user_id="u1", organization_id="u1", visibility="private"
        )
        self.current_user = MagicMock(side_effect=fake_current_user)
        self.patches = [
            patch("open_webui.utils.artifacts.ARTIFACTS_DIR", self.artifacts),
            patch("open_webui.utils.organizations.Chats", self.chats),
            patch.object(artifacts_router, "get_current_user", self.current_user),
        ]
        for p in self.patches:
            p.start()
        artifacts_router._file_access.clear()
        self.app = FastAPI()
        self.app.include_router(artifacts_router.router, prefix="/api/v1/chats")
        self.client = TestClient(self.app)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        artifacts_router._file_access.clear()
        self.tmp.cleanup()

    def get(self, rest, method="GET", key=KEY, **headers):
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return self.client.request(
            method, f"/api/v1/chats/{CHAT}/artifacts/files/{rest}", headers=headers
        )


class FilesRouteTest(FilesHttpBase):
    def test_serves_any_file_as_a_download(self):
        res = self.get("out/f.zarr/precip/0.0")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.content, bytes(range(100)))
        self.assertEqual(self.get("out/f.zarr/.zgroup").json(), {"zarr_format": 2})
        self.assertEqual(self.get("notes.csv").text, "a,b\n")
        res = self.get("page.html")
        self.assertEqual(res.headers["content-type"], "application/octet-stream")
        self.assertEqual(res.headers["content-security-policy"], "sandbox")
        self.assertEqual(res.headers["x-content-type-options"], "nosniff")

    def test_range_and_head(self):
        res = self.get("out/f.zarr/precip/0.0", Range="bytes=10-19")
        self.assertEqual(res.status_code, 206)
        self.assertEqual(res.content, bytes(range(10, 20)))
        res = self.get("out/f.zarr/precip/0.0", method="HEAD")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers["content-length"], "100")
        self.assertEqual(res.content, b"")

    def test_missing_file_is_404_so_zarr_uses_the_fill_value(self):
        self.assertEqual(self.get("out/f.zarr/precip/9.9").status_code, 404)
        self.assertEqual(self.get("out/f.zarr/.zmetadata").status_code, 404)

    def test_paths_outside_the_chat_folder_are_refused(self):
        # Encoded so the client does not fold the dots away.
        self.assertEqual(self.get("..%2F..%2Fx.zarr%2F.zgroup").status_code, 400)

    def test_root_dot_entries_are_never_served_or_listed(self):
        for rest in (".cache/secret.txt", ".cache/", ".env", "link/secret.txt"):
            with self.subTest(rest=rest):
                self.assertEqual(self.get(rest).status_code, 404)
        listing = self.get("").text
        self.assertNotIn(".cache", listing)
        self.assertNotIn(".env", listing)
        self.assertIn('href="notes.csv"', listing)
        self.assertIn('href="out/"', listing)

    def test_folders_list_their_children_as_links_with_nested_dotfiles(self):
        res = self.get("out/f.zarr")
        self.assertEqual(res.status_code, 200)
        self.assertIn('href=".zgroup"', res.text)
        self.assertIn('href="precip/"', res.text)
        self.assertIn('href=".zarray"', self.get("out/f.zarr/precip/").text)

    def test_needs_a_signed_in_reader(self):
        self.assertEqual(self.get("notes.csv", key=None).status_code, 403)
        self.chats.get_chat_access_row.return_value = ChatAccessRow(
            id=CHAT, user_id="other", organization_id="other", visibility="private"
        )
        with patch("open_webui.utils.organizations.is_member", return_value=False):
            self.assertEqual(self.get("notes.csv").status_code, 401)

    def test_zarr_routes_are_gone(self):
        for rest in ("zarr/out/f.zarr/.zgroup", "zarr/meta?path=out/f.zarr"):
            with self.subTest(rest=rest):
                url = f"/api/v1/chats/{CHAT}/artifacts/{rest}"
                self.assertEqual(self.client.get(url).status_code, 404)


class FileAccessCacheTest(FilesHttpBase):
    def test_repeat_reads_skip_auth_and_the_chat_lookup(self):
        for _ in range(50):
            self.assertEqual(self.get("out/f.zarr/precip/0.0").status_code, 200)
        # Every database read on this path goes through these two.
        self.assertEqual(self.current_user.call_count, 1)
        self.assertEqual(self.chats.get_chat_access_row.call_count, 1)

    def test_each_token_and_org_is_checked_on_its_own(self):
        self.get("out/f.zarr/.zgroup")
        self.get("out/f.zarr/.zgroup", **{"X-Organization-Id": "org-2"})
        self.get("out/f.zarr/.zgroup", key="sk-wrong")
        self.assertEqual(self.current_user.call_count, 3)

    def test_a_denial_is_not_cached(self):
        self.chats.get_chat_access_row.return_value = None
        self.assertEqual(self.get("out/f.zarr/.zgroup").status_code, 401)
        self.chats.get_chat_access_row.return_value = ChatAccessRow(
            id=CHAT, user_id="u1", organization_id="u1", visibility="private"
        )
        self.assertEqual(self.get("out/f.zarr/.zgroup").status_code, 200)

    def test_access_is_checked_again_after_the_ttl(self):
        clock = [1000.0]
        with patch.object(artifacts_router.time, "monotonic", lambda: clock[0]):
            self.get("out/f.zarr/.zgroup")
            clock[0] += artifacts_router.FILE_ACCESS_TTL - 1
            self.get("out/f.zarr/.zgroup")
            self.assertEqual(self.current_user.call_count, 1)
            clock[0] += 2
            self.chats.get_chat_access_row.return_value = None
            self.assertEqual(self.get("out/f.zarr/.zgroup").status_code, 401)

    def test_cache_is_bounded(self):
        with patch.object(artifacts_router, "FILE_ACCESS_MAX", 3):
            for i in range(10):
                self.get("out/f.zarr/.zgroup", **{"X-Organization-Id": f"o{i}"})
            self.assertLessEqual(len(artifacts_router._file_access), 3)


class XarrayOverHttpTest(FilesHttpBase):
    """xr.open_zarr against a real server, with the key in storage_options."""

    def setUp(self):
        super().setUp()
        import uvicorn

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        self.port = sock.getsockname()[1]
        self.server = uvicorn.Server(uvicorn.Config(self.app, log_level="error"))
        self.thread = threading.Thread(
            target=lambda: asyncio.run(self.server.serve(sockets=[sock])), daemon=True
        )
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started and time.monotonic() < deadline:
            time.sleep(0.02)

    def tearDown(self):
        self.server.should_exit = True
        self.thread.join(timeout=10)
        super().tearDown()

    def open(self, rel, **kw):
        import xarray as xr

        url = f"http://127.0.0.1:{self.port}/api/v1/chats/{CHAT}/artifacts/files/{rel}"
        return xr.open_zarr(
            url, storage_options={"headers": {"Authorization": f"Bearer {KEY}"}}, **kw
        )

    def write(self, rel, consolidated, zarr_format=3):
        import numpy as np
        import xarray as xr

        ds = xr.Dataset(
            {"precip": (("time", "lat"), np.arange(40.0).reshape(8, 5))},
            coords={"time": np.arange(8), "lat": np.linspace(-2, 2, 5)},
            attrs={"title": "t"},
        )
        ds.to_zarr(
            self.root / rel,
            consolidated=consolidated,
            zarr_format=zarr_format,
            encoding={"precip": {"chunks": (2, 5)}},
        )
        return ds

    def test_open_and_slice_v2_and_v3_consolidated_and_not(self):
        cases = (("v2c.zarr", True, 2), ("sub/v2u.zarr", False, 2), ("v3u.zarr", False, 3))
        for rel, consolidated, zarr_format in cases:
            with self.subTest(rel=rel):
                ds = self.write(rel, consolidated, zarr_format)
                got = self.open(rel, consolidated=consolidated)
                self.assertEqual(got.attrs["title"], "t")
                self.assertEqual(
                    got.precip.isel(time=slice(2, 4)).values.tolist(),
                    ds.precip.isel(time=slice(2, 4)).values.tolist(),
                )

    def test_missing_chunks_read_as_the_fill_value(self):
        self.write("m.zarr", False)
        (self.root / "m.zarr" / "precip" / "c" / "0" / "0").unlink()
        got = self.open("m.zarr", consolidated=False)
        self.assertTrue(got.precip.isel(time=0).isnull().all())


if __name__ == "__main__":
    unittest.main()
