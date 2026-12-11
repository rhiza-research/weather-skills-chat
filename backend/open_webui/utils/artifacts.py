import asyncio
import contextlib
import functools
import hashlib
import io
import json
import logging
import os
import shutil
import stat
import subprocess
import tarfile
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from open_webui.env import ARTIFACTS_DIR
from open_webui.utils.chat_timing import log_timing

log = logging.getLogger(__name__)

ZARR_MARKERS = (".zgroup", ".zarray", "zarr.json")
INTERMEDIATE_RESULTS_DIRNAME = "intermediate_results"
# setgid + ug+rwx so new children inherit this group and stay group-writable.
# Owner matches the tool-runner uid so skills can write files the chat created.
SANDBOX_DIR_MODE = 0o2775
SANDBOX_FILE_MODE = 0o664
SANDBOX_OWNER_UID = 1000
SANDBOX_OWNER_GID = 1000


def own_sandbox_path(path: Path) -> None:
    """Chown/chmod one inode so the runner can read and write it."""
    if path.is_symlink() or not path.exists():
        return
    try:
        os.chown(path, SANDBOX_OWNER_UID, SANDBOX_OWNER_GID, follow_symlinks=False)
    except OSError:
        log.debug("could not chown %s", path, exc_info=True)
    mode = SANDBOX_DIR_MODE if path.is_dir() else SANDBOX_FILE_MODE
    try:
        os.chmod(path, mode)
    except OSError:
        log.debug("could not chmod %s", path, exc_info=True)


def own_sandbox_tree(path: Path) -> None:
    """Chown/chmod a file or a directory and everything under it."""
    if path.is_symlink() or not path.exists():
        return
    own_sandbox_path(path)
    if path.is_dir():
        for child in path.iterdir():
            own_sandbox_tree(child)


def make_sandbox_dir(path: Path, root: Path) -> Path:
    """Create a folder that inherits the chat's group and stays group-writable."""
    previous = os.umask(0o002)
    try:
        path.mkdir(parents=True, exist_ok=True)
    finally:
        os.umask(previous)
    root = root.resolve()
    cursor = path.resolve()
    # A link planted in the chat can make this resolve outside it; own nothing there.
    while cursor == root or root in cursor.parents:
        own_sandbox_path(cursor)
        if cursor == root:
            break
        cursor = cursor.parent
    return path


@functools.lru_cache(maxsize=8)
def _artifacts_root(artifacts_dir: Path) -> Path:
    """ARTIFACTS_DIR with symlinks resolved, once per process, not per lookup."""
    return artifacts_dir.resolve()


def _sandbox_prepared(root: Path) -> bool:
    """One stat: intermediate_results exists with the runner's owner and mode.

    chat_sandbox creates it last, so it also means the chat folder is ready.
    Sandboxes made before folders were re-owned fail this and are repaired.
    """
    try:
        info = os.stat(root / INTERMEDIATE_RESULTS_DIRNAME)
    except OSError:
        return False
    return (
        stat.S_ISDIR(info.st_mode)
        and info.st_uid == SANDBOX_OWNER_UID
        and stat.S_IMODE(info.st_mode) == SANDBOX_DIR_MODE
    )


# A chat's workspace is set when the chat is created and cleared only when the
# workspace is deleted, which empties this cache here. Another process keeps
# resolving that workspace's chats to its folder for up to this long.
SANDBOX_DIRNAME_TTL = 60.0
SANDBOX_DIRNAME_MAX = 10_000
_sandbox_dirnames: dict[str, tuple[str, float]] = {}


def sandbox_dirname(chat_id: str) -> str:
    """The folder in ARTIFACTS_DIR that holds a chat's files: its workspace's
    when the chat is attached to one, else its own. A workspace's id, a share
    link's, or any id that is not a chat's names its own folder. One indexed
    read, cached."""
    chat_id = str(chat_id)
    now = time.monotonic()
    cached = _sandbox_dirnames.get(chat_id)
    if cached and cached[1] > now:
        return cached[0]
    from open_webui.models.chats import Chats

    dirname = Chats.get_workspace_id(chat_id) or chat_id
    if len(_sandbox_dirnames) >= SANDBOX_DIRNAME_MAX:
        _sandbox_dirnames.clear()  # atomic, unlike evicting while other threads insert
    _sandbox_dirnames[chat_id] = (dirname, now + SANDBOX_DIRNAME_TTL)
    return dirname


def chat_sandbox(chat_id: str) -> Path:
    t0 = time.perf_counter()
    chat_id = str(chat_id)
    if not chat_id or "/" in chat_id or "\\" in chat_id or chat_id in (".", ".."):
        raise ValueError("Invalid chat id")
    root = _artifacts_root(ARTIFACTS_DIR) / sandbox_dirname(chat_id)
    prepared = _sandbox_prepared(root)
    if not prepared:
        make_sandbox_dir(root, root)
        make_sandbox_dir(root / INTERMEDIATE_RESULTS_DIRNAME, root)
    log_timing(
        "juicefs.chat_sandbox",
        time.perf_counter() - t0,
        chat_id=chat_id,
        prepared=prepared,
    )
    return root


def intermediate_results_dir(chat_id: str) -> Path:
    return chat_sandbox(chat_id) / INTERMEDIATE_RESULTS_DIRNAME


def _assert_within(root: Path, target: Path) -> Path:
    target = target.resolve()
    if target != root and root not in target.parents:
        raise ValueError("Path escapes the allowed directory")
    return target


def copy_intermediate_result(
    chat_id: str,
    path: str,
    direction: str,
    destination: str | None = None,
) -> dict:
    """Copy a file/dir between the chat sandbox and intermediate_results.

    direction:
      - "in":  sandbox → intermediate_results
      - "out": intermediate_results → sandbox
    """
    root = chat_sandbox(chat_id)
    intermediate = intermediate_results_dir(chat_id)
    direction = (direction or "").strip().lower()
    if direction not in ("in", "out"):
        raise ValueError("direction must be 'in' or 'out'")

    rel = (path or "").strip().lstrip("/")
    if not rel or rel in (".", INTERMEDIATE_RESULTS_DIRNAME):
        raise ValueError("Provide a relative file or folder path")
    if rel == INTERMEDIATE_RESULTS_DIRNAME or rel.startswith(
        INTERMEDIATE_RESULTS_DIRNAME + "/"
    ):
        raise ValueError(
            f"Do not include '{INTERMEDIATE_RESULTS_DIRNAME}/' in path; "
            "use direction instead"
        )

    dest_rel = (destination or "").strip().lstrip("/") if destination else None
    if dest_rel and (
        dest_rel == INTERMEDIATE_RESULTS_DIRNAME
        or dest_rel.startswith(INTERMEDIATE_RESULTS_DIRNAME + "/")
    ):
        raise ValueError(
            f"Do not include '{INTERMEDIATE_RESULTS_DIRNAME}/' in destination"
        )

    if direction == "in":
        src = _assert_within(root, root / rel)
        if src == intermediate or intermediate in src.parents:
            raise ValueError("Source is already inside intermediate_results")
        dest_name = dest_rel or Path(rel).name
        dest = _assert_within(intermediate, intermediate / dest_name)
    else:
        src = _assert_within(intermediate, intermediate / rel)
        dest_name = dest_rel or Path(rel).name
        dest = _assert_within(root, root / dest_name)
        if dest == intermediate or intermediate in dest.parents:
            raise ValueError("Destination must be outside intermediate_results")

    if not src.exists():
        raise FileNotFoundError(f"Source not found: {rel}")

    make_sandbox_dir(dest.parent, root)
    if dest.exists():
        if dest.is_dir():
            shutil.rmtree(dest)
        else:
            dest.unlink()

    if src.is_dir():
        # Copy links as links: following one would read the server's own files.
        shutil.copytree(src, dest, symlinks=True)
        own_sandbox_tree(dest)
        kind = "directory"
    else:
        shutil.copy2(src, dest)
        own_sandbox_path(dest)
        kind = "file"

    src_label = (
        rel
        if direction == "in"
        else f"{INTERMEDIATE_RESULTS_DIRNAME}/{rel}"
    )
    dest_label = (
        f"{INTERMEDIATE_RESULTS_DIRNAME}/{dest.relative_to(intermediate).as_posix()}"
        if direction == "in"
        else dest.relative_to(root).as_posix()
    )
    return {
        "ok": True,
        "direction": direction,
        "kind": kind,
        "source": src_label,
        "destination": dest_label,
    }


def resolve_in_sandbox(chat_id: str, relpath: str) -> Path:
    root = chat_sandbox(chat_id)
    target = (root / (relpath or ".")).resolve()
    if target != root and root not in target.parents:
        raise ValueError("Path escapes the chat artifact sandbox")
    return target


def create_folder(chat_id: str, path: str) -> dict:
    """Create a directory (and parents) inside the chat artifact sandbox."""
    rel = (path or "").strip().lstrip("/")
    if not rel or rel in (".",):
        raise ValueError("Provide a relative folder path under the chat sandbox")
    if "\x00" in rel:
        raise ValueError("Invalid path")

    root = chat_sandbox(chat_id)
    target = resolve_in_sandbox(chat_id, rel)
    if target == root:
        raise ValueError("Cannot create the sandbox root itself")

    if target.exists() and not target.is_dir():
        raise FileExistsError(
            f"A non-directory already exists at `{target.relative_to(root).as_posix()}`"
        )

    created = not target.exists()
    make_sandbox_dir(target, root)
    rel_out = target.relative_to(root).as_posix()
    return {
        "ok": True,
        "path": rel_out,
        "created": created,
        "existed": not created,
    }


def is_zarr_store(path: Path) -> bool:
    if not path.is_dir():
        return path.suffix == ".zarr"
    if path.name.endswith(".zarr"):
        return True
    return any((path / marker).exists() for marker in ZARR_MARKERS)


def classify_entry(path: Path) -> str:
    if is_zarr_store(path):
        return "zarr"
    if path.is_dir():
        return "directory"
    return "file"


IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}
# Interactive pages, such as Plotly figures saved with write_html.
HTML_SUFFIXES = {".html", ".htm"}
PROVENANCE_ATTR_PREFIXES = ("weather_skills_history", "rhiza_history")


def read_png_text_chunks(path: Path) -> dict[str, str]:
    """Read uncompressed tEXt (and decompressed zTXt) key/value pairs from a PNG."""
    import struct
    import zlib

    data = path.read_bytes()
    if len(data) < 8 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return {}

    texts: dict[str, str] = {}
    offset = 8
    while offset + 8 <= len(data):
        length = struct.unpack(">I", data[offset : offset + 4])[0]
        chunk_type = data[offset + 4 : offset + 8]
        start = offset + 8
        end = start + length
        if end + 4 > len(data):
            break
        chunk = data[start:end]
        offset = end + 4  # skip CRC

        if chunk_type == b"IEND":
            break
        if chunk_type == b"tEXt":
            try:
                key_b, value_b = chunk.split(b"\x00", 1)
                texts[key_b.decode("latin-1")] = value_b.decode("latin-1", errors="replace")
            except ValueError:
                continue
        elif chunk_type == b"zTXt":
            try:
                key_b, rest = chunk.split(b"\x00", 1)
                if not rest:
                    continue
                # method byte then zlib stream
                if rest[0] != 0:
                    continue
                value_b = zlib.decompress(rest[1:])
                texts[key_b.decode("latin-1")] = value_b.decode("utf-8", errors="replace")
            except Exception:
                continue
    return texts


def _is_provenance_key(key: str) -> bool:
    return any(key == prefix or key.startswith(f"{prefix}_") for prefix in PROVENANCE_ATTR_PREFIXES)


def _strip_provenance_png_bytes(data: bytes) -> bytes:
    """Drop weather-skills provenance text chunks from PNG bytes."""
    import struct
    import zlib

    if len(data) < 8 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return data

    out = bytearray(data[:8])
    offset = 8
    while offset + 8 <= len(data):
        length = struct.unpack(">I", data[offset : offset + 4])[0]
        chunk_type = data[offset + 4 : offset + 8]
        start = offset + 8
        end = start + length
        if end + 4 > len(data):
            break
        chunk = data[start:end]
        offset = end + 4

        keep = True
        if chunk_type in (b"tEXt", b"zTXt", b"iTXt"):
            key_b = chunk.split(b"\x00", 1)[0] if b"\x00" in chunk else b""
            key = key_b.decode("latin-1", errors="ignore")
            if _is_provenance_key(key):
                keep = False

        if keep:
            out.extend(struct.pack(">I", len(chunk)))
            out.extend(chunk_type)
            out.extend(chunk)
            crc = zlib.crc32(chunk_type)
            crc = zlib.crc32(chunk, crc) & 0xFFFFFFFF
            out.extend(struct.pack(">I", crc))

        if chunk_type == b"IEND":
            break

    return bytes(out)


def _strip_provenance_from_mapping(obj) -> bool:
    if not isinstance(obj, dict):
        return False
    changed = False
    for key in list(obj.keys()):
        if isinstance(key, str) and _is_provenance_key(key):
            del obj[key]
            changed = True
    return changed


def _strip_provenance_from_zarr_json(path_name: str, data: bytes) -> bytes:
    """Remove provenance attrs from zarr metadata files when present."""
    basename = Path(path_name).name
    if basename not in (".zattrs", ".zmetadata", "zarr.json"):
        return data
    try:
        doc = json.loads(data.decode("utf-8"))
    except Exception:
        return data

    changed = False
    if basename == ".zattrs":
        changed = _strip_provenance_from_mapping(doc)
    elif basename == ".zmetadata":
        attrs = ((doc.get("metadata") or {}).get(".zattrs")) if isinstance(doc, dict) else None
        changed = _strip_provenance_from_mapping(attrs)
    elif basename == "zarr.json" and isinstance(doc, dict):
        changed = _strip_provenance_from_mapping(doc.get("attributes") or doc.get("attrs"))

    if not changed:
        return data
    return json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sanitize_output_artifact_bytes(path_name: str, data: bytes) -> bytes:
    """Strip weather-skills provenance when copying execute_code outputs back."""
    if path_name.lower().endswith(".png"):
        return _strip_provenance_png_bytes(data)
    return _strip_provenance_from_zarr_json(path_name, data)


def _main_line(steps: list[dict]) -> list[dict]:
    """A flat history's steps from its last one back along each first input's node,
    returned oldest first. A flat history lists every step it joined, too many for crumbs."""
    by_id = {s["id"]: s for s in steps if isinstance(s.get("id"), str)}
    line, step = [], steps[-1]
    for _ in steps:  # bounds a node loop in a malformed file
        line.append(step)
        inp = step.get("input")
        first = inp[0] if isinstance(inp, list) and inp else inp
        node = first.get("node") if isinstance(first, dict) else None
        step = by_id.get(node) if isinstance(node, str) else None
        if step is None:
            break
    return line[::-1]


def _skill_names_from_chain(chain) -> list[str]:
    names: list[str] = []
    if not isinstance(chain, list):
        return names
    entries = [entry for entry in chain if isinstance(entry, dict)]
    if entries and "id" in entries[-1]:
        entries = _main_line(entries)
    for entry in entries:
        skill = entry.get("skill")
        if isinstance(skill, str) and skill.strip():
            names.append(skill.strip())
    return names


def _serialize_input_ref(inp) -> dict | list | None:
    """Shrink input refs for the UI: basename, plus the node that made it (flat
    history) or its own history (nested)."""
    if inp is None:
        return None
    if isinstance(inp, list):
        return [_serialize_input_ref(item) for item in inp]
    if not isinstance(inp, dict):
        return {"basename": str(inp)}
    out: dict = {}
    basename = inp.get("basename")
    if basename is not None:
        out["basename"] = basename
    elif "path" in inp:
        out["basename"] = Path(str(inp["path"])).name
    if "hash" in inp and inp["hash"] is not None:
        out["hash"] = inp["hash"]
    if isinstance(inp.get("node"), str):
        out["node"] = inp["node"]
    nested = inp.get("history")
    if isinstance(nested, list) and nested:
        out["history"] = _serialize_chain_steps(nested)
    return out or None


def _serialize_chain_steps(chain) -> list[dict]:
    steps: list[dict] = []
    if not isinstance(chain, list):
        return steps
    for entry in chain:
        if not isinstance(entry, dict):
            continue
        skill = entry.get("skill")
        if not isinstance(skill, str) or not skill.strip():
            continue
        step: dict = {"skill": skill.strip()}
        if isinstance(entry.get("id"), str):
            step["id"] = entry["id"]
        version = entry.get("version")
        if isinstance(version, str) and version:
            step["version"] = version
        args = entry.get("args")
        if isinstance(args, dict):
            step["args"] = args
        elif args is not None:
            step["args"] = {"value": args}
        else:
            step["args"] = {}
        step["input"] = _serialize_input_ref(entry.get("input"))
        steps.append(step)
    return steps


def _history_label_from_key(key: str) -> str | None:
    for prefix in (
        "weather_skills_history_",
        "rhiza_history_",
    ):
        if key.startswith(prefix):
            label = key[len(prefix) :]
            return label or None
    if key in ("weather_skills_history", "rhiza_history"):
        return None
    return None


def _parse_history_chains_from_text_map(texts: dict[str, str]) -> list[dict]:
    """Build labeled provenance branches from a key→JSON map (PNG tEXt or attrs)."""
    branches: list[dict] = []
    for key in sorted(texts.keys()):
        is_hist = key == "weather_skills_history" or key.startswith(
            "weather_skills_history_"
        )
        is_legacy = key == "rhiza_history" or key.startswith("rhiza_history_")
        if not (is_hist or is_legacy):
            continue
        try:
            parsed = json.loads(texts[key])
        except Exception:
            continue
        steps = _serialize_chain_steps(parsed)
        if not steps:
            continue
        branches.append(
            {
                "label": _history_label_from_key(key),
                "steps": steps,
                "crumbs": _skill_names_from_chain(parsed),
            }
        )
    return branches


def _provenance_payload(branches: list[dict]) -> dict | None:
    if not branches:
        return None
    # Flat crumbs: longest branch (stable breadcrumb for compact display).
    crumbs = max((b.get("crumbs") or [] for b in branches), key=len, default=[])
    return {"crumbs": crumbs, "branches": branches}


def provenance_for_png(path: Path) -> dict | None:
    try:
        texts = read_png_text_chunks(path)
    except Exception:
        return None
    return _provenance_payload(_parse_history_chains_from_text_map(texts))


def provenance_for_gif(path: Path) -> dict | None:
    """A GIF's comment block holds the bare JSON chain, with no key name."""
    from PIL import Image

    try:
        with Image.open(path) as img:
            comment = img.info.get("comment")
        texts = {"weather_skills_history": comment.decode("utf-8")} if comment else {}
    except Exception:
        return None
    return _provenance_payload(_parse_history_chains_from_text_map(texts))


# Provenance <meta> tags sit in the page head; an embedded Plotly page can be
# many MB after it, so only the start of the file is read.
HTML_HEAD_MAX_BYTES = 1024 * 1024


def read_html_meta_texts(path: Path) -> dict[str, str]:
    """weather_skills_history <meta name=... content=...> values from a page head."""
    from html.parser import HTMLParser

    texts: dict[str, str] = {}

    class _Head(HTMLParser):
        done = False

        def handle_starttag(self, tag, attrs):
            if self.done:
                return
            if tag == "body":
                self.done = True
                return
            if tag != "meta":
                return
            values = dict(attrs)
            name = values.get("name") or ""
            content = values.get("content")
            if content is not None and _is_provenance_key(name):
                texts[name] = content

        def handle_endtag(self, tag):
            if tag == "head":
                self.done = True

    parser = _Head(convert_charrefs=True)
    with path.open("rb") as f:
        data = f.read(HTML_HEAD_MAX_BYTES)
    end = data.lower().find(b"</head>")
    if end >= 0:
        data = data[: end + len(b"</head>")]
    parser.feed(data.decode("utf-8", errors="replace"))
    return texts


def provenance_for_html(path: Path) -> dict | None:
    try:
        texts = read_html_meta_texts(path)
    except Exception:
        return None
    return _provenance_payload(_parse_history_chains_from_text_map(texts))


def _read_zarr_attr_texts(path: Path) -> dict[str, str]:
    """Best-effort read of weather_skills_history attrs without opening via xarray."""
    texts: dict[str, str] = {}

    def _absorb(attrs: dict):
        if not isinstance(attrs, dict):
            return
        for key, value in attrs.items():
            if not isinstance(key, str):
                continue
            if not (
                key == "weather_skills_history"
                or key.startswith("weather_skills_history_")
                or key == "rhiza_history"
                or key.startswith("rhiza_history_")
            ):
                continue
            if isinstance(value, (dict, list)):
                texts[key] = json.dumps(value)
            elif isinstance(value, str):
                texts[key] = value

    zattrs = path / ".zattrs"
    if zattrs.is_file():
        try:
            _absorb(json.loads(zattrs.read_text()))
        except Exception:
            pass

    zmetadata = path / ".zmetadata"
    if zmetadata.is_file() and not texts:
        try:
            meta = json.loads(zmetadata.read_text())
            _absorb((meta.get("metadata") or {}).get(".zattrs") or {})
        except Exception:
            pass

    zarr_json = path / "zarr.json"
    if zarr_json.is_file() and not texts:
        try:
            meta = json.loads(zarr_json.read_text())
            _absorb(meta.get("attributes") or meta.get("attrs") or {})
        except Exception:
            pass

    return texts


def provenance_for_zarr(path: Path) -> dict | None:
    try:
        texts = _read_zarr_attr_texts(path)
    except Exception:
        return None
    return _provenance_payload(_parse_history_chains_from_text_map(texts))


def provenance_crumbs_for_path(path: Path) -> list[str]:
    """Return oldest-first skill names from weather_skills_history, or []."""
    payload = provenance_for_png(path) if path.is_file() else None
    if not payload:
        return []
    return list(payload.get("crumbs") or [])


def _provenance_for_entry(path: Path, kind: str) -> dict | None:
    if kind == "image" and path.suffix.lower() == ".png":
        return provenance_for_png(path)
    if kind == "image" and path.suffix.lower() == ".gif":
        return provenance_for_gif(path)
    if kind == "html":
        return provenance_for_html(path)
    if kind == "zarr":
        return provenance_for_zarr(path)
    return None


@functools.lru_cache(maxsize=500_000)
def _provenance_names(path: str, kind: str, signature: tuple | None) -> tuple | None:
    """Crumbs and branch names of one artifact. The signature (mtime, size of the file
    holding the history) only keys the cache, so a rewritten artifact is read again."""
    prov = _provenance_for_entry(Path(path), kind)
    return prov and (
        prov.get("crumbs") or [],
        [
            {"label": b.get("label"), "crumbs": b.get("crumbs") or []}
            for b in prov.get("branches") or []
        ],
    )


@functools.lru_cache(maxsize=500_000)
def _image_size(path: str, signature: tuple) -> tuple[int, int] | None:
    """(width, height) of an image shown upright, or None. signature only keys the cache."""
    from PIL import Image

    try:
        with Image.open(path) as image:
            width, height = image.size
            # EXIF orientations 5 to 8 turn the image a quarter.
            turned = image.getexif().get(0x0112, 1) > 4
    except Exception:
        return None
    return (height, width) if turned else (width, height)


def _history_signature(path: Path, kind: str, stat) -> tuple | None:
    """(mtime, size) of the file holding the history, to key _provenance_names."""
    history = stat
    if kind == "zarr":
        for name in ("zarr.json", ".zattrs"):
            with contextlib.suppress(OSError):
                history = (path / name).stat()
                break
    return history and (history.st_mtime_ns, history.st_size)


def artifact_provenance(
    chat_id: str, rel_path: str, crumbs_only: bool = False
) -> dict | None:
    """Crumbs and full branches for one sandbox entry, or None. Blocks on JuiceFS.

    crumbs_only: just {"crumbs": [...]}, from the cache the listing uses."""
    path = resolve_in_sandbox(chat_id, rel_path)
    if not path.exists():
        raise FileNotFoundError(rel_path)
    kind = classify_entry(path)
    if kind == "file" and path.suffix.lower() in IMAGE_SUFFIXES:
        kind = "image"
    elif kind == "file" and path.suffix.lower() in HTML_SUFFIXES:
        kind = "html"
    if crumbs_only:
        stat = path.stat() if path.is_file() else None
        names = _provenance_names(
            str(path), kind, _history_signature(path, kind, stat)
        )
        return names and {"crumbs": names[0]}
    return _provenance_for_entry(path, kind)



def list_artifacts(
    chat_id: str,
    path: str | None = None,
    depth: int | None = None,
    provenance: bool = True,
    provenance_depth: int | None = 1,
) -> list[dict]:
    """List a chat's sandbox. Blocks on JuiceFS; async code uses list_artifacts_async.

    path: only the entry at this relative path and everything under it, exactly
    as if the full listing were filtered by path. Folders that do not lead to
    it are not walked. Paths in the result stay relative to the sandbox root.
    depth: how many folder levels to list below path, or below the root
    (1 = direct contents). Folders at the limit are listed with ``truncated``
    set. None lists every level.
    provenance: read provenance from images, HTML pages and Zarr stores, and the
    size of images. Each read opens the file, so turning it off makes large
    listings much cheaper.
    provenance_depth: read provenance only this many folder levels below path,
    or below the root, counted like depth. Deeper entries are listed without
    it; artifact_provenance reads one on request. None reads every level,
    which parses each file's whole history: seconds on a large chat.
    A listing of the whole sandbox also deletes the AVIF copies of images
    deleted or rewritten.
    """
    if depth is not None and depth < 1:
        raise ValueError("depth must be at least 1")
    if provenance_depth is not None and provenance_depth < 1:
        raise ValueError("provenance_depth must be at least 1")
    t0 = time.perf_counter()
    root = chat_sandbox(chat_id)
    prefix = path or ""
    base = prefix.rstrip("/")
    base_levels = len(base.split("/")) if base else 0
    entries = []
    copies = set()

    def walk(directory: Path):
        for path in sorted(directory.iterdir()):
            # Hide dotfiles/dirs (uv cache, HOME scratch under Landlock, etc.)
            # and links, which can point outside the chat or back into it.
            if path.name.startswith(".") or path.is_symlink():
                continue
            rel = path.relative_to(root).as_posix()
            if prefix and rel != prefix and not rel.startswith(base + "/"):
                # Outside the requested path: only walk on toward it.
                if (
                    prefix.startswith(rel + "/")
                    and path.is_dir()
                    and not is_zarr_store(path)
                ):
                    walk(path)
                continue
            kind = classify_entry(path)
            if kind == "file" and path.suffix.lower() in IMAGE_SUFFIXES:
                kind = "image"
            elif kind == "file" and path.suffix.lower() in HTML_SUFFIXES:
                kind = "html"
            is_file = path.is_file()
            stat = path.stat() if is_file else None
            if stat and path.suffix.lower() in PREVIEW_SUFFIXES:
                copies.add(_preview_path(path, file_etag(stat)))
            item = {
                "path": rel,
                "name": path.name,
                "kind": kind,
                "is_dir": path.is_dir(),
                "size": stat.st_size if stat else None,
                # Lets an open preview notice the file was rewritten.
                "modified": int(stat.st_mtime * 1000) if stat else None,
            }
            level = rel.count("/") + 1 - base_levels
            names = None
            if provenance and (provenance_depth is None or level <= provenance_depth):
                names = _provenance_names(
                    str(path), kind, _history_signature(path, kind, stat)
                )
            if names:
                # Names only: full steps grow with every step and the list is
                # pushed to every watching tab. artifact_provenance reads them.
                item["provenance"], item["provenance_branches"] = names
            if provenance and kind == "image" and stat:
                size = _image_size(str(path), (stat.st_mtime_ns, stat.st_size))
                if size:
                    item["width"], item["height"] = size
            # Walk directories, but do not descend into zarr stores.
            descend = path.is_dir() and kind != "zarr"
            if descend and depth is not None and level >= depth:
                item["truncated"] = True
                descend = False
            entries.append(item)
            if descend:
                walk(path)

    walk(root)
    if not prefix and depth is None:
        for copy in (root / PREVIEWS_DIRNAME).glob("*.avif"):
            if copy not in copies:
                copy.unlink(missing_ok=True)
    log_timing(
        "juicefs.list_artifacts",
        time.perf_counter() - t0,
        chat_id=chat_id,
        n=len(entries),
        depth=depth,
        provenance=provenance,
        provenance_depth=provenance_depth,
    )
    return entries


async def list_artifacts_async(
    chat_id: str,
    path: str | None = None,
    depth: int | None = None,
    provenance: bool = True,
    provenance_depth: int | None = 1,
) -> list[dict]:
    """list_artifacts on a worker thread, so the walk never blocks the event loop."""
    return await asyncio.to_thread(
        list_artifacts,
        chat_id,
        path=path,
        depth=depth,
        provenance=provenance,
        provenance_depth=provenance_depth,
    )


# Measured on staging: 32 workers clone a 98k-file chat about 2.5x faster
# than juicefs's default of 4.
CLONE_THREADS = 32
# Every copy gives up after this long. A "copying" marker older than this,
# plus some slack, means the copy died, for example with its pod.
COPY_TIMEOUT_SECONDS = 180
COPY_MARKER_SLACK_SECONDS = 30
# A failed or unavailable juicefs clone falls back to a plain copy only below
# both limits: the plain copy managed about 20 files a second on staging.
PLAIN_COPY_MAX_FILES = 500
PLAIN_COPY_MAX_BYTES = 500 * 1024 * 1024
# Passed to juicefs rmr; the same as its default.
REMOVE_THREADS = 50
# Deleted files wait here this long, so a wrong delete can be undone by hand.
TRASH_DIRNAME = ".trash"
TRASH_DAYS = 7
COPY_MARKER = ".artifact-copy"
COPY_STAGING_DIRNAME = ".artifact-copy-staging"


class SandboxCopyError(Exception):
    """A chat's files could not be copied; its copy marker says failed."""


def _check_deadline(deadline: float) -> None:
    if time.monotonic() > deadline:
        raise SandboxCopyError("artifact copy timed out")


def _copy_sandbox_entry(src: Path, dest: Path, deadline: float | None = None) -> None:
    """Copy a file or directory. Symlinks are kept as links, not followed."""
    if deadline is not None:
        _check_deadline(deadline)
    if src.is_symlink():
        if dest.is_symlink() or dest.exists():
            if dest.is_dir() and not dest.is_symlink():
                shutil.rmtree(dest)
            else:
                dest.unlink()
        dest.symlink_to(src.readlink())
        return
    if src.is_dir():
        dest.mkdir(parents=True, exist_ok=True)
        own_sandbox_path(dest)
        for child in src.iterdir():
            _copy_sandbox_entry(child, dest / child.name, deadline)
        return
    if src.is_file():
        dest.parent.mkdir(parents=True, exist_ok=True)
        own_sandbox_path(dest.parent)
        dest.write_bytes(src.read_bytes())
        own_sandbox_path(dest)


def _remove_path(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif path.is_symlink() or path.exists():
        path.unlink()


def _remove_tree(path: Path) -> None:
    """``juicefs rmr`` deletes on the metadata server, much faster than a walk.
    Without it, or for what it leaves, the walk only deletes a folder below the
    plain-copy limits; a larger one is left for a later try."""
    if shutil.which("juicefs"):
        result = subprocess.run(
            ["juicefs", "rmr", "--threads", str(REMOVE_THREADS), str(path)],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            log.warning("juicefs rmr of %s failed: %s", path, result.stderr.strip())
    if not path.exists():
        return
    if _small_enough_for_plain_copy(path, skip_hidden=False):
        shutil.rmtree(path, ignore_errors=True)
    else:
        log.warning("%s is too large to delete without juicefs rmr", path)


def _small_enough_for_plain_copy(src: Path, skip_hidden: bool = True) -> bool:
    """Count files and bytes, stopping as soon as either limit is passed."""
    files = size = 0
    for entry in src.iterdir():
        if skip_hidden and entry.name.startswith("."):
            continue
        if entry.is_dir() and not entry.is_symlink():
            paths = (Path(root) / name for root, _, names in os.walk(entry) for name in names)
        else:
            paths = iter([entry])
        for path in paths:
            files += 1
            try:
                size += path.lstat().st_size
            except OSError:
                pass
            if files > PLAIN_COPY_MAX_FILES or size > PLAIN_COPY_MAX_BYTES:
                return False
    return True


def _juicefs_clone(src: Path, dest: Path, deadline: float) -> bool:
    """Copy-on-write clone; False when juicefs reports a failure.

    The clone shares data with the source until either side changes, keeps
    the source's owner and mode, and only shows dest once it is complete.
    """
    _check_deadline(deadline)
    try:
        result = subprocess.run(
            [
                "juicefs",
                "clone",
                "--preserve",
                "--threads",
                str(CLONE_THREADS),
                str(src),
                str(dest),
            ],
            capture_output=True,
            text=True,
            timeout=deadline - time.monotonic(),
        )
    except subprocess.TimeoutExpired:
        # shortcut: the mount may finish the clone after the CLI is killed; it
        # lands in the staging folder, which is deleted or replaced. Upgrade if
        # stray clones show up in chat folders.
        raise SandboxCopyError("artifact copy timed out")
    if result.returncode == 0:
        return True
    log.warning("juicefs clone of %s failed: %s", src, result.stderr.strip())
    return False


def _write_copy_marker(root: Path, state: str, started: float) -> None:
    (root / COPY_MARKER).write_text(json.dumps({"state": state, "started": started}))


def mark_copy_started(chat_id: str) -> None:
    """Show a chat's copy as running before copy_sandbox starts in the background."""
    _write_copy_marker(chat_sandbox(str(chat_id)), "copying", time.time())


def artifact_copy_state(chat_id: str) -> str:
    """"copying", "failed", or "done" (no marker: nothing is being copied)."""
    chat_id = str(chat_id)
    if not chat_id or "/" in chat_id or "\\" in chat_id or chat_id in (".", ".."):
        raise ValueError("Invalid chat id")
    try:
        marker = json.loads((_artifacts_root(ARTIFACTS_DIR) / chat_id / COPY_MARKER).read_text())
    except FileNotFoundError:
        return "done"
    except (OSError, ValueError):
        return "failed"
    state = marker.get("state")
    if state == "copying":
        age = time.time() - float(marker.get("started") or 0)
        if age > COPY_TIMEOUT_SECONDS + COPY_MARKER_SLACK_SECONDS:
            return "failed"
        return "copying"
    return "failed"


def copy_sandbox(src_chat_id: str, dest_chat_id: str) -> None:
    """Copy a chat's visible files into another chat, or raise SandboxCopyError.

    Each top-level entry is cloned into a hidden staging folder in dest, and
    only when all are there are they renamed into place, replacing the empty
    intermediate_results a new chat starts with. Dest never shows half-copied
    files. A ``.artifact-copy`` marker in dest says "copying" until the copy is
    done, when it is removed, or "failed". A failed or unavailable juicefs
    clone falls back to a plain copy only for a small chat, and the whole copy
    gives up after COPY_TIMEOUT_SECONDS. Root dot entries (``.local``,
    ``.cache``) are skipped; dotfiles inside copied folders, such as zarr
    ``.zarray``, are kept.
    """
    t0 = time.perf_counter()
    started = time.time()
    deadline = time.monotonic() + COPY_TIMEOUT_SECONDS
    artifacts_root = _artifacts_root(ARTIFACTS_DIR)
    src = (artifacts_root / sandbox_dirname(src_chat_id)).resolve()
    dest = chat_sandbox(str(dest_chat_id))
    if src == dest or not src.is_dir() or artifacts_root not in src.parents:
        return
    _write_copy_marker(dest, "copying", started)
    staging = dest / COPY_STAGING_DIRNAME
    juicefs = shutil.which("juicefs")
    small = None  # counted only when a plain copy is needed
    try:
        _remove_tree(staging)
        staging.mkdir()
        for entry in src.iterdir():
            if entry.name.startswith("."):
                continue
            target = staging / entry.name
            if juicefs and _juicefs_clone(entry, target, deadline):
                continue
            if small is None:
                small = _small_enough_for_plain_copy(src)
            if not small:
                raise SandboxCopyError(
                    f"chat {src_chat_id} is too large to copy without juicefs clone"
                )
            if target.exists() or target.is_symlink():
                _remove_path(target)
            _copy_sandbox_entry(entry, target, deadline)
        for entry in staging.iterdir():
            os.rename(entry, dest / entry.name)
        staging.rmdir()
        make_sandbox_dir(dest / INTERMEDIATE_RESULTS_DIRNAME, dest)
        (dest / COPY_MARKER).unlink()
    except Exception as e:
        log.exception("Failed to copy the files of chat %s to %s", src_chat_id, dest_chat_id)
        _remove_tree(staging)
        _write_copy_marker(dest, "failed", started)
        if isinstance(e, SandboxCopyError):
            raise
        raise SandboxCopyError(str(e)) from e
    finally:
        log_timing(
            "juicefs.copy_sandbox",
            time.perf_counter() - t0,
            src_chat_id=src_chat_id,
            dest_chat_id=dest_chat_id,
        )


# Reading provenance opens each file, so only this many files get it.
ARTIFACT_NOTE_PROVENANCE_FILES = 40


def artifact_carryover_note(chat_id: str, source_title: str) -> str:
    """Tell the model which files a chat started with, or that it has none.

    Lists every entry; the first files also name the skills that made them.
    Blocks on JuiceFS.
    """
    root = chat_sandbox(chat_id)
    entries = [
        e
        for e in list_artifacts(chat_id, provenance=False)
        if e["path"] != INTERMEDIATE_RESULTS_DIRNAME
    ]
    files = [e for e in entries if e["kind"] != "directory"]
    if not files:
        # Still a note: the new chat opens as a chat, not the welcome screen, only with one.
        return f'This chat has been started from the chat "{source_title}". It has no files from that chat.'
    traced = {e["path"] for e in files[:ARTIFACT_NOTE_PROVENANCE_FILES]}
    lines = [
        f"This chat has been started with {len(files)} "
        f'file{"" if len(files) == 1 else "s"} from the chat "{source_title}". '
        "Please check what exists and explore these files before downloading "
        "anything again:"
    ]
    for entry in entries:
        slash = "/" if entry["kind"] == "directory" else ""
        line = f"- `{entry['path']}{slash}` ({entry['kind']})"
        if entry["path"] in traced:
            prov = _provenance_for_entry(root / entry["path"], entry["kind"])
            if prov and prov.get("crumbs"):
                line += " made by " + " → ".join(prov["crumbs"])
        lines.append(line)
    return "\n".join(lines)


# Top-level names a workspace note lists before it says how many more there are.
WORKSPACE_NOTE_TOP_LEVEL = 30


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def _size(count: float) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if count < 1000 or unit == "GB":
            return f"{count:.0f} {unit}" if unit == "bytes" else f"{count:.1f} {unit}"
        count /= 1000


def workspace_note(workspace_id: str, name: str, copied: bool = False) -> str:
    """Tell the model its chat works in a workspace, or (copied) started with a
    copy of one, with counts of what the workspace holds. Blocks on JuiceFS."""
    entries = [
        e
        for e in list_artifacts(workspace_id, provenance=False)
        if e["path"] != INTERMEDIATE_RESULTS_DIRNAME
        and not e["path"].startswith(INTERMEDIATE_RESULTS_DIRNAME + "/")
    ]
    if copied:
        intro = (
            f'This chat has been started with a copy of the workspace "{name}". '
            "Changes here do not reach the workspace."
        )
    else:
        intro = (
            f'This chat works in the persistent workspace "{name}". The '
            "workspace's files are this chat's files: they are kept after this "
            "chat ends and are shared with the workspace's other chats and "
            "scheduled tasks."
        )
    files = [e for e in entries if e["kind"] != "directory"]
    if not files:
        return f"{intro} The workspace had no files when this chat started."
    kinds = [
        _plural(count, noun)
        for count, noun in (
            (sum(e["kind"] == "zarr" for e in files), "Zarr store"),
            (sum(e["kind"] == "image" for e in files), "image"),
            (sum(e["kind"] == "html" for e in files), "HTML page"),
            (sum(e["kind"] == "file" for e in files), "other file"),
        )
        if count
    ]
    # Nothing to break down when every file is a plain one.
    breakdown = f" ({', '.join(kinds)})" if len(kinds) > 1 or "other" not in kinds[0] else ""
    folders = len(entries) - len(files)
    size = sum(e["size"] or 0 for e in files)
    top = [
        f"`{e['path']}{'/' if e['kind'] == 'directory' else ''}`"
        for e in entries
        if "/" not in e["path"]
    ]
    more = len(top) - WORKSPACE_NOTE_TOP_LEVEL
    listed = ", ".join(top[:WORKSPACE_NOTE_TOP_LEVEL]) + (
        f" and {more} more" if more > 0 else ""
    )
    return (
        f"{intro} When this chat started the workspace held "
        f"{_plural(len(files), 'file')}{breakdown} in "
        f"{_plural(folders, 'folder')}, {_size(size)} outside Zarr stores. "
        f"At the top level: {listed}. List and explore the artifact directory "
        "with list_artifacts before downloading anything again."
    )


def delete_sandbox(chat_id: str) -> bool:
    """Move a chat's own folder, or a workspace's, to the trash at once; True
    when it is gone. A chat attached to a workspace has no folder of its own,
    so deleting it leaves the workspace's files. empty_trash deletes them for
    good after TRASH_DAYS."""
    root = (ARTIFACTS_DIR / chat_id).resolve()
    if root.exists() and ARTIFACTS_DIR.resolve() in root.parents:
        trash = ARTIFACTS_DIR.resolve() / TRASH_DIRNAME
        trash.mkdir(exist_ok=True)
        os.rename(root, trash / root.name)
    return not root.exists()


# Images in the chat show an AVIF copy at most PREVIEW_WIDTH wide; full screen
# and downloads use the original, which is also served until the copy is ready.
# - A copy is made in the background, a few at a time, on the image's first view.
# - Copies live in the chat's hidden PREVIEWS_DIRNAME folder, one per image
#   version, so they survive deploys and go to the trash with the chat. A
#   listing of the chat's files removes copies of images deleted or rewritten.
# - Browsers revalidate an image by file_etag. Image sizes for the chat's boxes
#   come from _image_size, cached per file version.
PREVIEWS_DIRNAME = ".previews"
PREVIEW_SUFFIXES = IMAGE_SUFFIXES - {".gif", ".svg"}
PREVIEW_WIDTH = 1280
PREVIEW_MAX_PIXELS = 40_000_000
PREVIEW_AVIF = {"quality": 85, "subsampling": "4:4:4", "max_threads": 2}
_preview_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="preview")
_previews_pending: set[Path] = set()


def file_etag(stat) -> str:
    """A file's version as its HTTP ETag, which also names its AVIF copy."""
    return f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"'


def _preview_path(source: Path, etag: str) -> Path:
    """Where this version of a sandbox image keeps its AVIF copy."""
    chat, *rel = source.relative_to(_artifacts_root(ARTIFACTS_DIR)).parts
    name = hashlib.sha256("/".join(rel).encode()).hexdigest()[:32]
    version = etag.strip('"')
    folder = _artifacts_root(ARTIFACTS_DIR) / chat / PREVIEWS_DIRNAME
    return folder / f"{name}-{version}.avif"


def image_preview(source: Path, etag: str) -> Path | None:
    """The AVIF copy of source, or None while it is made or when there is none."""
    out = _preview_path(source, etag)
    if out.is_file():
        return out
    if out not in _previews_pending:
        _previews_pending.add(out)
        _preview_pool.submit(_make_preview, source, out)
    return None


def _make_preview(source: Path, out: Path) -> None:
    from PIL import Image
    from open_webui.utils.task_image import shrink_image

    tmp = out.with_name(f"{out.name}.{os.getpid()}.tmp")
    try:
        with Image.open(source) as image:
            # 16-bit and float images, animations and very large images keep the original.
            if (
                image.mode not in ("RGB", "RGBA", "P", "L", "LA")
                or getattr(image, "is_animated", False)
                or image.width * image.height > PREVIEW_MAX_PIXELS
            ):
                return
            # Only the width is capped, also when EXIF rotation swaps the sides.
            box = (PREVIEW_WIDTH, max(image.size))
            data = shrink_image(image, box, "AVIF", **PREVIEW_AVIF)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(data)
        os.replace(tmp, out)
    except Exception:
        log.debug("no preview for %s", source, exc_info=True)
        tmp.unlink(missing_ok=True)
    finally:
        _previews_pending.discard(out)


def empty_trash() -> int:
    """Delete what has been in the trash TRASH_DAYS; how many trash folders went."""
    cutoff = time.time() - TRASH_DAYS * 86400
    trash = ARTIFACTS_DIR.resolve() / TRASH_DIRNAME
    if not trash.is_dir():
        return 0
    deleted = 0
    for entry in trash.iterdir():
        # A move keeps mtime but sets ctime, so ctime is when it was deleted.
        if entry.lstat().st_ctime <= cutoff:
            _remove_tree(entry)
            deleted += not entry.exists()
    return deleted


def write_bytes(chat_id: str, relpath: str, data: bytes) -> Path:
    t0 = time.perf_counter()
    target = resolve_in_sandbox(chat_id, relpath)
    make_sandbox_dir(target.parent, chat_sandbox(chat_id))
    target.write_bytes(data)
    own_sandbox_path(target)
    log_timing(
        "juicefs.write_bytes",
        time.perf_counter() - t0,
        chat_id=chat_id,
        bytes=len(data),
        relpath=relpath,
    )
    return target


def copy_upload_into_chat_sandbox(chat_id: str, filename: str, data: bytes) -> str:
    """Write an uploaded file at the sandbox root (skills cwd) under a safe basename."""
    name = Path(filename or "upload").name.replace("\x00", "").strip()
    if not name or name in (".", ".."):
        name = "upload"
    dest = write_bytes(chat_id, name, data)
    return dest.relative_to(chat_sandbox(chat_id)).as_posix()


EXECUTE_CODE_MAX_ARCHIVE_BYTES = 50 * 1024 * 1024


def normalize_sandbox_relpath(path: str) -> str:
    rel = (path or "").strip().replace("\\", "/").lstrip("/")
    if not rel or rel in (".",):
        raise ValueError("Provide a relative artifact path")
    if "\x00" in rel:
        raise ValueError("Invalid path")
    parts = Path(rel).parts
    if any(part in ("", "..") for part in parts):
        raise ValueError("Path escapes the chat artifact sandbox")
    return Path(*parts).as_posix()


# A failed or unavailable juicefs summary falls back to a walk only up to this
# many files: the walk managed about 1,500 files a second on staging.
SIZE_WALK_MAX_FILES = 5000
SIZE_SUMMARY_TIMEOUT_SECONDS = 60


class TooManyFilesToSize(ValueError):
    """A folder too large to walk, and juicefs could not size it."""


def _juicefs_tree_size(path: Path) -> int | None:
    """``juicefs summary`` reads the metadata server: 3 s for a 98k-file folder
    on staging, where a walk took 66 s. It counts disk usage (4 KiB blocks per
    file and folder), so it reads about 1% above the bytes. None on failure."""
    if not shutil.which("juicefs"):
        return None
    try:
        result = subprocess.run(
            ["juicefs", "summary", "--depth", "0", "--csv", str(path)],
            capture_output=True,
            text=True,
            timeout=SIZE_SUMMARY_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        log.warning("juicefs summary of %s timed out", path)
        return None
    if result.returncode != 0:
        log.warning("juicefs summary of %s failed: %s", path, result.stderr.strip())
        return None
    # PATH,SIZE,DIRS,FILES header, then the root row.
    try:
        return int(result.stdout.splitlines()[1].rsplit(",", 3)[1])
    except (IndexError, ValueError):
        log.warning("juicefs summary of %s printed %r", path, result.stdout)
        return None


def sandbox_tree_size(path: Path) -> int:
    """Bytes in a file or folder. Raises TooManyFilesToSize for a folder over
    SIZE_WALK_MAX_FILES that juicefs could not size."""
    if path.is_file():
        return path.stat().st_size
    size = _juicefs_tree_size(path)
    if size is not None:
        return size
    total = files = 0
    # os.walk does not follow symlinked folders; symlinked files are skipped.
    for dirpath, _, filenames in os.walk(path):
        for name in filenames:
            files += 1
            if files > SIZE_WALK_MAX_FILES:
                raise TooManyFilesToSize(
                    f"{path.name} has over {SIZE_WALK_MAX_FILES} files, too many to size"
                )
            st = os.lstat(os.path.join(dirpath, name))
            if stat.S_ISREG(st.st_mode):
                total += st.st_size
    return total


def _tar_add_filter(tarinfo: tarfile.TarInfo):
    if tarinfo.issym() or tarinfo.islnk():
        return None
    return tarinfo


def _safe_tar_member_name(name: str) -> str:
    cleaned = (name or "").replace("\\", "/").lstrip("/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    if not cleaned or cleaned in (".",):
        raise ValueError("Invalid archive member path")
    return normalize_sandbox_relpath(cleaned)


def pack_sandbox_archive(chat_id: str, paths: list[str]) -> bytes:
    """Gzip-tar one or more sandbox files/directories (includes zarr internals)."""
    if not paths:
        raise ValueError("Provide at least one path to archive")
    resolved: list[tuple[str, Path]] = []
    total = 0
    seen: set[str] = set()
    for raw in paths:
        rel = normalize_sandbox_relpath(raw)
        if rel in seen:
            continue
        seen.add(rel)
        target = resolve_in_sandbox(chat_id, rel)
        if not target.exists():
            raise FileNotFoundError(f"Artifact not found: {rel}")
        total += sandbox_tree_size(target)
        if total > EXECUTE_CODE_MAX_ARCHIVE_BYTES:
            raise ValueError(
                f"Selected files exceed the {EXECUTE_CODE_MAX_ARCHIVE_BYTES} byte limit"
            )
        resolved.append((rel, target))

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for rel, target in resolved:
            tar.add(
                target,
                arcname=rel,
                recursive=True,
                filter=_tar_add_filter,
            )
    data = buf.getvalue()
    if len(data) > EXECUTE_CODE_MAX_ARCHIVE_BYTES:
        raise ValueError(
            f"Archive exceeds the {EXECUTE_CODE_MAX_ARCHIVE_BYTES} byte limit"
        )
    return data


def zip_entry_names(rels: list[str]) -> list[str]:
    """Each item's own name, so ``a/b.zarr`` zips as ``b.zarr/...`` and opens
    when uploaded again; full paths when two selected items share a name."""
    names = [Path(rel).name for rel in rels]
    return names if len(set(names)) == len(names) else rels


def pack_sandbox_zip(chat_id: str, paths: list[str]) -> bytes:
    """Zip one or more sandbox files/directories (includes zarr internals)."""
    if not paths:
        raise ValueError("Provide at least one path to archive")
    resolved: list[tuple[str, Path]] = []
    total = 0
    seen: set[str] = set()
    for raw in paths:
        rel = normalize_sandbox_relpath(raw)
        if rel in seen:
            continue
        seen.add(rel)
        target = resolve_in_sandbox(chat_id, rel)
        if not target.exists():
            raise FileNotFoundError(f"Artifact not found: {rel}")
        total += sandbox_tree_size(target)
        if total > EXECUTE_CODE_MAX_ARCHIVE_BYTES:
            raise ValueError(
                f"Selected files exceed the {EXECUTE_CODE_MAX_ARCHIVE_BYTES} byte limit"
            )
        resolved.append((rel, target))

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        names = zip_entry_names([rel for rel, _ in resolved])
        for name, (_, target) in zip(names, resolved):
            if target.is_file():
                zf.write(target, arcname=name)
                continue
            for child in sorted(target.rglob("*")):
                if not child.is_file() or child.is_symlink():
                    continue
                arcname = Path(name, child.relative_to(target)).as_posix()
                zf.write(child, arcname=arcname)
    data = buf.getvalue()
    if len(data) > EXECUTE_CODE_MAX_ARCHIVE_BYTES:
        raise ValueError(
            f"Archive exceeds the {EXECUTE_CODE_MAX_ARCHIVE_BYTES} byte limit"
        )
    return data


def extract_sandbox_archive(chat_id: str, data: bytes) -> list[str]:
    """Extract a gzip/tar archive into the chat sandbox. Returns written file paths."""
    if not data:
        raise ValueError("Empty archive")
    if len(data) > EXECUTE_CODE_MAX_ARCHIVE_BYTES:
        raise ValueError(
            f"Archive exceeds the {EXECUTE_CODE_MAX_ARCHIVE_BYTES} byte limit"
        )

    written: list[str] = []
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tar:
        for member in tar:
            if member.issym() or member.islnk():
                continue
            name = _safe_tar_member_name(member.name)
            dest = resolve_in_sandbox(chat_id, name)
            if member.isdir():
                make_sandbox_dir(dest, chat_sandbox(chat_id))
                continue
            if not member.isfile():
                continue
            handle = tar.extractfile(member)
            if handle is None:
                continue
            make_sandbox_dir(dest.parent, chat_sandbox(chat_id))
            payload = handle.read()
            payload = sanitize_output_artifact_bytes(name, payload)
            dest.write_bytes(payload)
            own_sandbox_path(dest)
            written.append(name)
    return written
