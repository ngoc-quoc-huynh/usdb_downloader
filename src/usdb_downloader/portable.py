"""Portable bundle layout and verification shared by builds and updates."""

import hashlib
import os
import stat
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Generator

if os.name == "nt":
    fcntl = None
else:
    import fcntl


class Bundle(NamedTuple):
    archive: str
    suffix: str

    def binary(self, name: str = "usdb-downloader") -> str:
        return name + self.suffix


MACOS = Bundle("usdb-downloader-macos-arm64.tar.gz", "")
WINDOWS = Bundle("usdb-downloader-windows-x64-setup.exe", ".exe")
BUNDLE = MACOS if sys.platform == "darwin" else WINDOWS

_bundle = getattr(sys, "_MEIPASS", None)
RUNTIME = Path(_bundle) if _bundle else None
RUNTIME_MARKER = ".usdb-runtime"
MAX_INVENTORY_BYTES = 1024 * 1024


@contextmanager
def runtime_lock(runtime: Path, *, exclusive: bool = False) -> Generator[None]:
    # Windows refuses to unlink a running EXE. macOS needs an explicit lock.
    if fcntl is None:
        yield
        return
    with (runtime / RUNTIME_MARKER).open("rb") as stream:
        mode = fcntl.LOCK_EX | fcntl.LOCK_NB if exclusive else fcntl.LOCK_SH
        fcntl.flock(stream, mode)
        yield


def inventory(runtime: Path, exe: Path) -> tuple[bytes, list[Path], list[Path]]:
    """Hash each path and its contents so partial cleanup can be retried."""
    checksums: list[bytes] = []
    files: list[Path] = []
    folders: list[Path] = []
    pending = [runtime, exe]
    remaining = 1024**3
    while pending:
        path = pending.pop()
        if path == runtime / RUNTIME_MARKER:
            continue
        try:
            info = path.lstat()
        except FileNotFoundError:
            if path == exe:
                continue  # The first file removed during cleanup.
            raise
        name = b"" if path == exe else os.fsencode(path.relative_to(runtime).as_posix())
        digest = hashlib.sha256(name + b"\0")
        if path.is_junction() or (path == exe and not stat.S_ISREG(info.st_mode)):
            raise OSError("Unexpected portable file")
        if stat.S_ISDIR(info.st_mode):
            digest.update(b"D")
            folders.append(path)
            pending.extend(path.iterdir())
        elif stat.S_ISLNK(info.st_mode):
            files.append(path)
            digest.update(b"L" + os.fsencode(path.readlink()) + b"\0")
        elif stat.S_ISREG(info.st_mode) and info.st_size <= remaining:
            files.append(path)
            remaining -= info.st_size
            with path.open("rb") as stream:
                digest.update(b"F" + hashlib.file_digest(stream, "sha256").digest())
        else:
            raise OSError("Unexpected portable file")
        checksums.append(digest.hexdigest().encode("ascii"))
        if len(checksums) * 65 > MAX_INVENTORY_BYTES:
            raise OSError("Too many portable files")
    return b"\n".join(sorted(checksums)), files, folders


def runtime_name(tag: str) -> str:
    return f"runtime-{tag}"


def tool(name: str) -> str:
    return str(RUNTIME / BUNDLE.binary(name)) if RUNTIME else name
