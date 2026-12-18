import asyncio
import hashlib
import html
import io
import logging
import os
import re
import sys
import time
import zlib
from email.utils import formatdate, parsedate_to_datetime
from pathlib import Path
from typing import Optional
from urllib.parse import quote, urlencode

import brotli
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    RedirectResponse,
    StreamingResponse,
)
from open_webui.constants import ERROR_MESSAGES
from open_webui.env import SRC_LOG_LEVELS
from open_webui.utils.artifacts import (
    HTML_SUFFIXES,
    IMAGE_SUFFIXES,
    PREVIEW_SUFFIXES,
    file_etag,
    image_preview,
    artifact_copy_state,
    artifact_provenance,
    extract_sandbox_archive,
    is_zarr_store,
    list_artifacts_async,
    normalize_sandbox_relpath,
    pack_sandbox_archive,
    resolve_in_sandbox,
    sandbox_tree_size,
    TooManyFilesToSize,
    write_file,
    zip_entry_names,
)
from open_webui.utils.archives import unpack_upload, unpacked_kind
from open_webui.utils.auth import (
    bearer_security,
    get_current_user,
    get_verified_user,
)
from open_webui.utils.organizations import require_chat_files_read, require_chat_write
from open_webui.utils.precompressed_static import accepts_avif, accepts_brotli

log = logging.getLogger(__name__)
log.setLevel(SRC_LOG_LEVELS["MAIN"])

router = APIRouter()

# A copied artifact link opened in a tab, whether a chat's or a share link's.
_ARTIFACT_LINK = re.compile(r"^/api/v1/(chats|shares)/[^/]+/artifacts/(content$|view/)")
MISSING_ARTIFACT_REDIRECT = "/?shared-missing=1"


async def artifact_link_exception_handler(request: Request, exc):
    """Send a tab opened on an artifact link that fails to the app instead of
    showing raw JSON. A dead or malformed link goes to the app, which says so
    and goes home or to sign-in. A missing or expired sign-in goes to sign-in,
    which comes back to the link. Chats answer a chat the user cannot read
    with 401 NOT_FOUND, the same as a missing one."""
    status_code = getattr(exc, "status_code", 422)
    if (
        request.headers.get("sec-fetch-dest") == "document"
        and _ARTIFACT_LINK.match(request.url.path)
        and 400 <= status_code < 500
    ):
        if status_code in (401, 403) and exc.detail != ERROR_MESSAGES.NOT_FOUND:
            link = request.url.path + (
                f"?{request.url.query}" if request.url.query else ""
            )
            query = urlencode({"redirect": link, "sign-in-required": 1})
            return RedirectResponse(f"/auth?{query}", status_code=303)
        return RedirectResponse(MISSING_ARTIFACT_REDIRECT, status_code=303)
    if isinstance(exc, RequestValidationError):
        return await request_validation_exception_handler(request, exc)
    return await http_exception_handler(request, exc)


ZIP_SCRIPT = Path(__file__).resolve().parent.parent / "utils" / "zip_stream.py"
ZIP_CHUNK_BYTES = 1024 * 1024
# Each download zips in its own process (about 20 MB plus 500 bytes per file);
# this caps how many run at once per server process. Running zips share one
# set of parallel reads (zip_stream.READ_THREADS), so with 8 each still gets 4.
ZIP_SLOTS = asyncio.Semaphore(8)
_running_zips: set[asyncio.subprocess.Process] = set()


def _tell_running_zips() -> None:
    """Each zip reads its share of the parallel reads from its stdin."""
    line = f"{len(_running_zips)}\n".encode()
    for proc in _running_zips:
        try:
            proc.stdin.write(line)
        except (BrokenPipeError, ConnectionResetError, RuntimeError):
            pass  # Exited; its own finally removes it.


async def _zip_stream(args: list[str]):
    async with ZIP_SLOTS:
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            str(ZIP_SCRIPT),
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            # One malloc arena per reader thread would pass zip_stream's 1 GB cap.
            env={**os.environ, "MALLOC_ARENA_MAX": "2"},
        )
        _running_zips.add(proc)
        _tell_running_zips()
        try:
            while chunk := await proc.stdout.read(ZIP_CHUNK_BYTES):
                yield chunk
            if await proc.wait():
                # Aborts the response, so the browser marks the download failed.
                raise RuntimeError(f"zip_stream exited with {proc.returncode}")
        finally:
            _running_zips.discard(proc)
            _tell_running_zips()
            if proc.returncode is None:
                proc.kill()
                await proc.wait()


def _zip_response(chat_id: str, paths: list[str], filename: str) -> StreamingResponse:
    """Stream a zip of sandbox files/folders (zarr internals included).

    Memory stays flat whatever the size: the zip is written as it is sent.
    """
    args: list[str] = []
    try:
        rels = list(dict.fromkeys(normalize_sandbox_relpath(p) for p in paths))
        for rel, name in zip(rels, zip_entry_names(rels)):
            target = resolve_in_sandbox(chat_id, rel)
            if not target.exists():
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Artifact not found: {rel}",
                )
            args += [name, str(target)]
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    return StreamingResponse(
        _zip_stream(args),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{chat_id}/artifacts")
async def get_artifacts(
    chat_id: str,
    depth: Optional[int] = Query(None, ge=1),
    provenance: bool = True,
    user=Depends(get_verified_user),
):
    await asyncio.to_thread(require_chat_files_read, chat_id, user)
    return await list_artifacts_async(chat_id, depth=depth, provenance=provenance)


@router.get("/{chat_id}/artifacts/copy")
async def get_artifact_copy(chat_id: str, user=Depends(get_verified_user)):
    """Whether this chat's files are still being copied in: copying, failed, or done."""
    await asyncio.to_thread(require_chat_files_read, chat_id, user)
    return {"state": await asyncio.to_thread(artifact_copy_state, chat_id)}


@router.get("/{chat_id}/artifacts/provenance")
def get_artifact_provenance(
    chat_id: str,
    path: str,
    crumbs: bool = False,
    user=Depends(get_verified_user),
):
    """Full provenance branches for one entry, or with crumbs only its crumbs."""
    require_chat_files_read(chat_id, user)
    try:
        provenance = artifact_provenance(chat_id, path, crumbs_only=crumbs)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except FileNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=ERROR_MESSAGES.NOT_FOUND
        )
    # Encoded here, in the threadpool: a lineage can run to megabytes, and FastAPI
    # would otherwise encode the returned dict on the event loop.
    return JSONResponse(provenance)


@router.get("/{chat_id}/artifacts/size")
def get_artifact_size(chat_id: str, path: str, user=Depends(get_verified_user)):
    """Total bytes of a file or folder, so the browser can warn before a big
    download; null when it is too large to size."""
    require_chat_files_read(chat_id, user)
    try:
        target = resolve_in_sandbox(chat_id, normalize_sandbox_relpath(path))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    if not target.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=ERROR_MESSAGES.NOT_FOUND
        )
    try:
        return {"size": sandbox_tree_size(target)}
    except TooManyFilesToSize:
        return {"size": None}


@router.get("/{chat_id}/artifacts/content")
def get_artifact_content(
    chat_id: str,
    path: str,
    request: Request,
    user=Depends(get_verified_user),
    preview: bool = False,
):
    require_chat_files_read(chat_id, user)
    try:
        target = resolve_in_sandbox(chat_id, path)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    if is_zarr_store(target) or target.is_dir():
        name = target.name.rstrip("/") or "artifacts"
        if not name.endswith(".zip"):
            name = f"{name}.zip"
        return _zip_response(chat_id, [path], name)
    if not target.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=ERROR_MESSAGES.NOT_FOUND
        )
    # The chat shows images by fetching this. Same policy as HTML views: the
    # browser keeps a copy and asks before each use, and an unchanged file
    # answers 304 with no body.
    st = target.stat()
    etag = file_etag(st)
    last_modified = formatdate(st.st_mtime, usegmt=True)
    headers = {
        "Cache-Control": "private, no-cache",
        "ETag": etag,
        "Last-Modified": last_modified,
    }
    # A preview is the image's smaller AVIF copy once it is made, else the original.
    copy = None
    if preview and target.suffix.lower() in PREVIEW_SUFFIXES:
        headers["Vary"] = "Accept"
        if accepts_avif(request.headers.get("accept")):
            copy = image_preview(target, etag)
        if copy:
            etag = headers["ETag"] = f'{etag[:-1]}-avif"'
    if _not_modified(request, etag, last_modified):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    # Images open in a tab from a copied link; the sandbox keeps an SVG's
    # scripts from running as the user.
    inline = target.suffix.lower() in IMAGE_SUFFIXES
    if inline:
        headers["Content-Security-Policy"] = "sandbox"
        headers["X-Content-Type-Options"] = "nosniff"
    if copy:
        return FileResponse(
            copy,
            media_type="image/avif",
            filename=f"{target.stem}.avif",
            content_disposition_type="inline",
            headers=headers,
        )
    return FileResponse(
        target,
        filename=target.name,
        content_disposition_type="inline" if inline else "attachment",
        headers=headers,
        stat_result=st,
    )


# HTML artifacts (for example Plotly figures) are shown in iframes. The CSP
# sandbox makes the browser give the page its own opaque origin, so its scripts
# cannot read this app's storage or cookies or call its API as the user. The
# header applies even when the URL is opened directly in a tab.
HTML_VIEW_HEADERS = {
    "Content-Security-Policy": "sandbox allow-scripts allow-downloads",
    "X-Content-Type-Options": "nosniff",
    # Third-party scripts the page loads (Plotly's CDN) do not learn the chat id.
    "Referrer-Policy": "no-referrer",
    # The browser keeps a copy but asks before each use; an unchanged file
    # answers 304 with no body (see the ETag below).
    "Cache-Control": "private, no-cache",
    "Vary": "Accept-Encoding",
}

# Reports a fixed-size Plotly figure's size so the chat can scale the frame;
# read only. Appended inline because the sandboxed page cannot load the app's
# own files.
REPORT_SIZE_SCRIPT = (
    Path(__file__).resolve().parent.parent / "static" / "artifact" / "report-size.js"
).read_bytes()
VIEW_CHUNK_BYTES = 1024 * 1024
# Part of the ETag, so a deploy that changes the appended script is not served
# from a browser's cached copy.
REPORT_SIZE_SCRIPT_TAG = hashlib.sha256(REPORT_SIZE_SCRIPT).hexdigest()[:8]


def _html_with_size_report(target: Path):
    with target.open("rb") as f:
        while chunk := f.read(VIEW_CHUNK_BYTES):
            yield chunk
    yield b"\n<script>\n" + REPORT_SIZE_SCRIPT + b"\n</script>\n"


def _gzip_stream(chunks):
    """Gzip a byte stream as it goes. Plotly pages are mostly JSON and shrink
    about 3x; nothing in front of the app compresses them."""
    compressor = zlib.compressobj(6, zlib.DEFLATED, 31)
    for chunk in chunks:
        out = compressor.compress(chunk)
        if out:
            yield out
    yield compressor.flush()


def _brotli_stream(chunks):
    compressor = brotli.Compressor(quality=5)
    for chunk in chunks:
        if out := compressor.process(chunk):
            yield out
    yield compressor.finish()


def _view_validators(target: Path) -> tuple[str, str]:
    st = target.stat()
    # Weak: the gzipped and plain bodies differ byte for byte.
    etag = f'W/"{st.st_mtime_ns:x}-{st.st_size:x}-{REPORT_SIZE_SCRIPT_TAG}"'
    return etag, formatdate(st.st_mtime, usegmt=True)


def _not_modified(request: Request, etag: str, last_modified: str) -> bool:
    if_none_match = request.headers.get("if-none-match")
    if if_none_match is not None:
        tags = [t.strip() for t in if_none_match.split(",")]
        return "*" in tags or etag in tags or etag.removeprefix("W/") in tags
    if_modified_since = request.headers.get("if-modified-since")
    if if_modified_since:
        try:
            return parsedate_to_datetime(last_modified) <= parsedate_to_datetime(
                if_modified_since
            )
        except (TypeError, ValueError):
            return False
    return False


@router.get("/{chat_id}/artifacts/view/{path:path}")
def view_html_artifact(
    chat_id: str, path: str, request: Request, user=Depends(get_verified_user)
):
    require_chat_files_read(chat_id, user)
    try:
        target = resolve_in_sandbox(chat_id, path)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    if not target.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=ERROR_MESSAGES.NOT_FOUND
        )
    if target.suffix.lower() not in HTML_SUFFIXES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Only .html artifacts can be viewed",
        )
    etag, last_modified = _view_validators(target)
    headers = {**HTML_VIEW_HEADERS, "ETag": etag, "Last-Modified": last_modified}
    if _not_modified(request, etag, last_modified):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    body = _html_with_size_report(target)
    accept = request.headers.get("accept-encoding", "")
    if accepts_brotli(accept):
        headers["Content-Encoding"] = "br"
        body = _brotli_stream(body)
    elif "gzip" in accept.lower():
        headers["Content-Encoding"] = "gzip"
        body = _gzip_stream(body)
    return StreamingResponse(
        body, media_type="text/html; charset=utf-8", headers=headers
    )


@router.get("/{chat_id}/artifacts/archive")
def get_artifact_archive(
    chat_id: str,
    path: list[str] = Query(..., min_length=1),
    format: str = Query("tar.gz"),
    user=Depends(get_verified_user),
):
    require_chat_files_read(chat_id, user)
    fmt = (format or "tar.gz").lower().strip()
    if fmt not in ("tar.gz", "zip"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="format must be tar.gz or zip",
        )
    ext = ".zip" if fmt == "zip" else ".tar.gz"
    if len(path) == 1:
        name = path[0].rstrip("/").split("/")[-1] or "artifacts"
        if not name.endswith(ext):
            name = f"{name}{ext}"
    else:
        name = f"artifacts{ext}"
    if fmt == "zip":
        return _zip_response(chat_id, path, name)
    try:
        data = pack_sandbox_archive(chat_id, path)
    except FileNotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/gzip",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.post("/{chat_id}/artifacts/archive")
async def upload_artifact_archive(
    chat_id: str,
    file: UploadFile = File(...),
    user=Depends(get_verified_user),
):
    await asyncio.to_thread(require_chat_write, chat_id, user)
    data = await file.read()
    try:
        written = await asyncio.to_thread(extract_sandbox_archive, chat_id, data)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    from open_webui.utils.chat_realtime import schedule_artifacts

    schedule_artifacts(chat_id)
    return {"ok": True, "written": written}


# An unpack can hold a worker thread for minutes, and every request shares those
# threads. So each server process unpacks this many at once, one per user.
UNPACK_SLOTS = 2
_unpacking: set[str] = set()  # ids of the users with an unpack running


def _unpack_in_slot(user_id: str, *args) -> str:
    # Freed here, not in the route: the thread outlives a dropped request.
    try:
        return unpack_upload(*args)
    finally:
        _unpacking.discard(user_id)


@router.post("/{chat_id}/artifacts")
async def upload_artifact(
    chat_id: str,
    path: str = Form(...),
    file: UploadFile = File(...),
    user=Depends(get_verified_user),
):
    await asyncio.to_thread(require_chat_write, chat_id, user)
    # Copied files are renamed into place at the end and would replace an upload.
    if await asyncio.to_thread(artifact_copy_state, chat_id) == "copying":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Wait for the artifact copy to finish before uploading.",
        )
    kind = unpacked_kind(path)
    if kind:
        if user.id in _unpacking:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Another upload of yours is still being unpacked. Wait for it to finish, then upload this one again.",
            )
        if len(_unpacking) >= UNPACK_SLOTS:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="The server is busy unpacking other uploads. Try again in a minute.",
            )
        _unpacking.add(user.id)
    try:
        if kind:
            rel = await asyncio.to_thread(
                _unpack_in_slot, user.id, chat_id, path, file.file, kind
            )
        else:
            rel = normalize_sandbox_relpath(path)
            await asyncio.to_thread(write_file, chat_id, rel, file.file)
    except FileExistsError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    from open_webui.utils.chat_realtime import schedule_artifacts

    schedule_artifacts(chat_id)
    # The path the model is told, which for an unpacked archive is its folder.
    return {"path": rel}


# Serves the chat's artifact folder like a plain file server, so tools that read
# over HTTP (`xr.open_zarr(url)`, fsspec) work against it. A Zarr store has
# thousands of chunks, so the access check is cached.
# shortcut: per-process, allow-only cache; access removed elsewhere (a revoked
# key, a chat made private, a removed member) keeps working for up to
# FILE_ACCESS_TTL seconds, and an admin's API-key allowlist entry narrower than
# a chat is only checked on a miss. Upgrade to explicit invalidation if that
# delay is ever too long.
FILE_ACCESS_TTL = 60.0
FILE_ACCESS_MAX = 10_000
_file_access: dict[tuple[str, str, str], float] = {}


def file_read_access(
    chat_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    auth_token: Optional[HTTPAuthorizationCredentials] = Depends(bearer_security),
) -> None:
    token = (auth_token.credentials if auth_token else None) or request.cookies.get(
        "token", ""
    )
    key = (
        hashlib.sha256(token.encode()).hexdigest(),
        chat_id,
        request.headers.get("X-Organization-Id", ""),
    )
    now = time.monotonic()
    if _file_access.get(key, 0.0) > now:
        return
    user = get_verified_user(get_current_user(request, background_tasks, auth_token))
    require_chat_files_read(chat_id, user)
    if len(_file_access) >= FILE_ACCESS_MAX:
        _file_access.clear()  # atomic, unlike evicting while other threads insert
    _file_access[key] = now + FILE_ACCESS_TTL


def _folder_listing(target: Path, is_root: bool) -> Response:
    # fsspec lists a folder by reading the links on its page; a trailing slash
    # marks a subfolder. Needed for Zarr stores without consolidated metadata.
    links = "".join(
        f'<a href="{quote(e.name)}{"/" if e.is_dir() else ""}">{html.escape(e.name)}</a>\n'
        for e in sorted(target.iterdir(), key=lambda e: e.name)
        if not (is_root and e.name.startswith("."))
    )
    return Response(
        f"<!doctype html><html><body>\n{links}</body></html>",
        media_type="text/html; charset=utf-8",
        headers={
            "Content-Security-Policy": "sandbox",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.api_route("/{chat_id}/artifacts/files/{path:path}", methods=["GET", "HEAD"])
def read_artifact_file(
    chat_id: str, path: str, _access: None = Depends(file_read_access)
):
    try:
        target = resolve_in_sandbox(chat_id, path)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    root = resolve_in_sandbox(chat_id, "")
    # Dot entries at the root are the sandbox's own (uv cache, HOME scratch).
    # Checked on the resolved path, so a symlink cannot reach them either.
    parts = target.relative_to(root).parts
    # Zarr reads a 404 as "no such key" and uses the fill value for a chunk.
    if parts and parts[0].startswith("."):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=ERROR_MESSAGES.NOT_FOUND
        )
    if target.is_dir():
        return _folder_listing(target, is_root=not parts)
    if not target.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=ERROR_MESSAGES.NOT_FOUND
        )
    # Every file is a download on this origin: an HTML or SVG artifact must not
    # run as the user. FileResponse answers HEAD and Range (sharded stores).
    return FileResponse(
        target,
        media_type="application/octet-stream",
        headers={
            "Cache-Control": "private, no-cache",
            "Content-Security-Policy": "sandbox",
            "X-Content-Type-Options": "nosniff",
        },
    )
