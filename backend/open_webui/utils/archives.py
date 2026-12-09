"""Uploaded archives the chat unpacks into a folder instead of keeping as one file.

Only ``.zarr.zip`` is unpacked today. To unpack another kind, add an
``ArchiveKind`` to ``UNPACKED_ARCHIVES`` (with a member reader for a new
format, e.g. tar) and drop it from ``isUnsupportedArchive`` in
``src/lib/utils/index.ts``.
"""

import logging
import os
import shutil
import stat
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Callable, Iterator, NamedTuple, Optional

from open_webui.env import SRC_LOG_LEVELS
from open_webui.utils.artifacts import (
    chat_sandbox,
    make_sandbox_dir,
    normalize_sandbox_relpath,
    own_sandbox_path,
    resolve_in_sandbox,
)

log = logging.getLogger(__name__)
log.setLevel(SRC_LOG_LEVELS["MAIN"])

# Headers can lie about sizes, so both limits are counted while unpacking.
UNPACK_MAX_BYTES = 5 * 1024**3
UNPACK_MAX_FILES = 100_000


class Member(NamedTuple):
    name: str
    is_dir: bool
    is_file: bool  # False for links and anything else that is skipped
    open: Callable[[], BinaryIO]


def _zip_members(fileobj: BinaryIO) -> Iterator[Member]:
    with zipfile.ZipFile(fileobj) as zf:
        for info in zf.infolist():
            # The Unix file type, when the zip records one; links have their own.
            kind = stat.S_IFMT(info.external_attr >> 16)
            plain = kind in (0, stat.S_IFREG, stat.S_IFDIR)
            yield Member(
                info.filename,
                info.is_dir(),
                plain and not info.is_dir(),
                lambda info=info: zf.open(info),
            )


@dataclass(frozen=True)
class ArchiveKind:
    suffix: str  # matched against the upload's name, case ignored
    container: str  # taken off the name to name the folder: rain.zarr.zip -> rain.zarr
    members: Callable[[BinaryIO], Iterator[Member]]


UNPACKED_ARCHIVES = (ArchiveKind(".zarr.zip", ".zip", _zip_members),)


def unpacked_kind(filename: str) -> Optional[ArchiveKind]:
    lower = (filename or "").lower()
    return next((k for k in UNPACKED_ARCHIVES if lower.endswith(k.suffix)), None)


def _skipped(parts: tuple[str, ...]) -> bool:
    """What macOS Finder adds to the zips it makes."""
    return parts[0] == "__MACOSX" or parts[-1] == ".DS_Store"


def unpack_upload(
    chat_id: str, relpath: str, fileobj: BinaryIO, kind: ArchiveKind
) -> str:
    """Unpack an uploaded archive where it would have been written; return the
    folder's path. An archive holding one top folder unpacks as that folder;
    otherwise its contents go in a folder named after the archive. An existing
    file or folder of that name is never replaced."""
    rel = normalize_sandbox_relpath(relpath)
    upload = Path(rel)
    root = chat_sandbox(chat_id)
    # Unpacked out of sight first, so a refused archive leaves nothing behind.
    staging = make_sandbox_dir(root / f".unpack-{uuid.uuid4().hex}", root)
    try:
        files = total = 0
        try:
            for member in kind.members(fileobj):
                name = normalize_sandbox_relpath(member.name)
                if _skipped(Path(name).parts):
                    continue
                dest = staging / name
                if member.is_dir:
                    make_sandbox_dir(dest, root)
                    continue
                if not member.is_file:
                    continue
                files += 1
                if files > UNPACK_MAX_FILES:
                    raise ValueError(
                        f"{upload.name} holds more than {UNPACK_MAX_FILES} files"
                    )
                make_sandbox_dir(dest.parent, root)
                with member.open() as src, dest.open("wb") as out:
                    while chunk := src.read(1 << 20):
                        total += len(chunk)
                        if total > UNPACK_MAX_BYTES:
                            raise ValueError(
                                f"{upload.name} unpacks to more than {UNPACK_MAX_BYTES} bytes"
                            )
                        out.write(chunk)
                own_sandbox_path(dest)
        except ValueError:
            raise
        except Exception as e:  # corrupt, encrypted or unsupported archives
            log.info("could not unpack %s: %s", rel, e)
            raise ValueError(f"{upload.name} could not be unpacked: {e}") from None

        tops = list(staging.iterdir())
        if not tops:
            raise ValueError(f"{upload.name} is empty")
        if len(tops) == 1 and tops[0].is_dir():
            src, name = tops[0], tops[0].name
        else:
            src, name = staging, upload.name[: -len(kind.container)] or "upload"
        dest_rel = (upload.parent / name).as_posix()
        dest = resolve_in_sandbox(chat_id, dest_rel)
        if dest.exists() or dest.is_symlink():
            raise FileExistsError(
                f"{dest_rel} already exists. Rename or delete it, then upload {upload.name} again."
            )
        make_sandbox_dir(dest.parent, root)
        os.rename(src, dest)
        return dest_rel
    finally:
        shutil.rmtree(staging, ignore_errors=True)
