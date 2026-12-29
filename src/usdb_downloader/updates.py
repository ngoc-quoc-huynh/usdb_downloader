"""GitHub release checks and portable CLI updates."""

import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import zipfile
from http.client import HTTPSConnection
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from typing import NamedTuple
from urllib.request import urlopen

from usdb_downloader import portable
from usdb_downloader.portable import WINDOWS

_REPO = "ngoc-quoc-huynh/usdb_downloader"
_MAX_DOWNLOAD = 512 * 1024 * 1024


class Release(NamedTuple):
    tag: str
    digest: str | None = None

    @property
    def url(self) -> str:
        return f"https://github.com/{_REPO}/releases/tag/{self.tag}"


class UpdateError(Exception):
    """A message safe to display to the user."""


def latest() -> Release | None:
    """Return a newer stable release, or None when already up to date."""
    connection = HTTPSConnection("api.github.com", timeout=3)
    try:
        connection.request(
            "GET",
            f"/repos/{_REPO}/releases/latest",
            headers={"User-Agent": "usdb-downloader"},
        )
        response = connection.getresponse()
        if response.status != 200:
            raise UpdateError("Could not check GitHub Releases. Try again later.")
        release = json.loads(response.read(128 * 1024))
    finally:
        connection.close()

    tag = release.get("tag_name")
    if not isinstance(tag, str) or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise UpdateError("GitHub returned an unexpected release version.")
    installed = tuple(map(int, version("usdb-downloader").split(".")))
    if tuple(map(int, tag[1:].split("."))) <= installed:
        return None
    if not portable.RUNTIME or portable.BUNDLE != WINDOWS:
        return Release(tag)

    for asset in release.get("assets", []):
        if asset.get("name") == WINDOWS.archive and asset.get("state") == "uploaded":
            digest = asset.get("digest")
            if isinstance(digest, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
                return Release(tag, digest)
    raise UpdateError(f"No verified {WINDOWS.archive} is available for {tag} yet.")


def _claim_check(output_dir: Path) -> bool:
    # Serialize the age check and marker replacement across CLI processes.
    lock = output_dir / ".usdb-update-check.lock"
    marker = output_dir / ".usdb-update-check"
    lock.mkdir()
    try:
        if marker.exists(follow_symlinks=False):
            info = marker.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size:
                return False
            if 0 <= time() - info.st_mtime < 86400:
                return False
        staged = lock / marker.name
        staged.touch(exist_ok=False)
        try:
            staged.replace(marker)
        finally:
            staged.unlink(missing_ok=True)
        return True
    finally:
        lock.rmdir()


def available(output_dir: Path) -> Release | None:
    """Check at most once a day per library without disrupting downloads."""
    try:
        return latest() if _claim_check(output_dir) else None
    except Exception:
        # A background release check must never fail a song download.
        return None


def download_verified(url: str, archive: Path, expected_digest: str) -> None:
    digest = hashlib.sha256()
    with urlopen(url, timeout=30) as response, archive.open("xb") as target:
        while chunk := response.read(1024 * 1024):
            if target.tell() + len(chunk) > _MAX_DOWNLOAD:
                raise UpdateError("The archive exceeds the download size limit.")
            digest.update(chunk)
            target.write(chunk)
    if f"sha256:{digest.hexdigest()}" != expected_digest:
        raise UpdateError("The archive failed its SHA-256 check. Try again later.")


def _unpack(archive: Path, stage: Path, tag: str) -> Path:
    runtime = stage / portable.runtime_name(tag)
    exe = stage / WINDOWS.binary()
    remaining = 2 * _MAX_DOWNLOAD

    with zipfile.ZipFile(archive) as bundle:
        for item in bundle.infolist():
            remaining -= item.file_size
            if remaining < 0:
                raise UpdateError("The unpacked update exceeds the size limit.")
            name = item.filename
            if (
                (name != exe.name and not name.startswith(runtime.name + "/"))
                or ".." in name.split("/")
                or "\\" in name
                or ":" in name
            ):
                raise UpdateError("Unexpected update contents.")
        bundle.extractall(stage)

    tools = [runtime / WINDOWS.binary(n) for n in ("ffmpeg", "ffprobe", "deno")]
    for path in [exe, *tools]:
        if not path.is_file(follow_symlinks=False):
            raise UpdateError(f"The update is missing a usable {path.name}.")
    result = subprocess.run(
        [exe, "--version"],
        cwd=stage,
        env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"},
        stdout=subprocess.PIPE,
        timeout=30,
        check=True,
    )
    if result.stdout.split()[-1:] != [tag[1:].encode()]:
        raise UpdateError("The new application reported a different version.")
    return runtime


def install(release: Release) -> None:
    """Stage a fresh runtime and keep the previous executable for rollback."""
    exe = Path(sys.executable)
    if (
        not portable.RUNTIME
        or portable.BUNDLE != WINDOWS
        or not release.digest
        or exe.name.lower() != WINDOWS.binary()
    ):
        raise UpdateError("Run the original portable Windows EXE to update in place.")
    folder = exe.parent
    backup = folder / WINDOWS.binary(f"usdb-downloader-v{version('usdb-downloader')}")
    destination = folder / portable.runtime_name(release.tag)
    if any(p.exists(follow_symlinks=False) for p in (backup, destination)):
        raise UpdateError("Update files exist. Extract a fresh copy separately.")

    with TemporaryDirectory(dir=folder) as directory:
        stage = Path(directory)
        archive = stage / WINDOWS.archive
        url = (
            f"https://github.com/{_REPO}/releases/download/{release.tag}/{archive.name}"
        )
        download_verified(url, archive, release.digest)
        runtime = _unpack(archive, stage, release.tag)
        # Windows locks loaded files. Leave the old runtime where it is and
        # rename the running executable instead of trying to overwrite it.
        new_exe = stage / WINDOWS.binary()
        try:
            runtime.rename(destination)
            exe.rename(backup)
            new_exe.rename(exe)
        except BaseException:
            # Ctrl+C can arrive after a rename succeeds. Once the new EXE
            # has moved into place, it needs the new runtime to stay there.
            if new_exe.exists() and not runtime.exists():
                if not exe.exists(follow_symlinks=False):
                    backup.rename(exe)
                destination.rename(runtime)
            raise
