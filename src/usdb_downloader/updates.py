"""GitHub release checks and portable CLI updates."""

import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tarfile
from contextlib import suppress
from http.client import HTTPSConnection
from importlib.metadata import version
from pathlib import Path
from time import time
from typing import TYPE_CHECKING, NamedTuple
from urllib.request import urlopen

from usdb_downloader import portable
from usdb_downloader.staging import staging_directory

if sys.platform == "win32":
    import winreg
else:
    winreg = None

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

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
    if not portable.RUNTIME:
        return Release(tag)

    archive = portable.BUNDLE.archive
    for asset in release.get("assets", []):
        if asset.get("name") == archive and asset.get("state") == "uploaded":
            digest = asset.get("digest")
            if isinstance(digest, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
                return Release(tag, digest)
    raise UpdateError(f"No verified {archive} is available for {tag} yet.")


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


def download_verified(
    url: str,
    archive: Path,
    expected_digest: str,
    on_progress: Callable[[str, float | None], None] | None = None,
) -> None:
    digest = hashlib.sha256()
    with urlopen(url, timeout=30) as response, archive.open("xb") as target:
        total = response.length if on_progress else None
        while chunk := response.read(1024 * 1024):
            if target.tell() + len(chunk) > _MAX_DOWNLOAD:
                raise UpdateError("The archive exceeds the download size limit.")
            digest.update(chunk)
            target.write(chunk)
            if on_progress:
                percent = min(100, target.tell() / total * 100) if total else None
                on_progress("Downloading", percent)
    if f"sha256:{digest.hexdigest()}" != expected_digest:
        raise UpdateError("The archive failed its SHA-256 check. Try again later.")


def _unpack(archive: Path, stage: Path, tag: str) -> Path:
    runtime = stage / portable.runtime_name(tag)
    exe = stage / portable.BUNDLE.binary()

    def check(items: Iterable[tuple[str, int]]) -> None:
        remaining = 2 * _MAX_DOWNLOAD
        for name, size in items:
            remaining -= size
            if remaining < 0:
                raise UpdateError("The unpacked update exceeds the size limit.")
            if (
                (name != exe.name and not f"{name}/".startswith(f"{runtime.name}/"))
                or ".." in name.split("/")
                or "\\" in name
                or ":" in name
            ):
                raise UpdateError("Unexpected update contents.")

    if portable.BUNDLE == portable.WINDOWS:
        # Portable mode only unpacks. It leaves PATH and the uninstaller alone.
        subprocess.run(
            [
                archive,
                "/VERYSILENT",
                "/SUPPRESSMSGBOXES",
                "/NORESTART",
                "/PORTABLE=1",
                f"/DIR={stage}",
            ],
            timeout=300,
            check=True,
        )
    else:
        with tarfile.open(archive, "r:gz") as bundle:
            check((item.name, item.size) for item in bundle)
            try:
                bundle.extractall(stage, filter="data")
            except tarfile.FilterError as error:
                raise UpdateError("Unexpected update contents.") from error

    tools = [runtime / portable.BUNDLE.binary(n) for n in ("ffmpeg", "ffprobe", "deno")]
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


def _remove_older(folder: Path, previous: str) -> None:
    """Delete versions older than the one kept for rollback."""
    # The running app loads modules from its EXE by path, and that is now the
    # new EXE. Avoid first-time imports here, such as the one in Path.glob.
    pattern = portable.runtime_name(r"v([0-9]+\.[0-9]+\.[0-9]+)")
    keep = tuple(map(int, previous.split(".")))
    for runtime in folder.iterdir():
        match = re.fullmatch(pattern, runtime.name)
        if not match:
            continue
        number = match[1]
        if tuple(map(int, number.split("."))) >= keep:
            continue
        marker = runtime / portable.RUNTIME_MARKER
        if (
            not runtime.is_dir(follow_symlinks=False)
            or runtime.is_junction()
            or not marker.is_file(follow_symlinks=False)
        ):
            continue
        with suppress(OSError), portable.runtime_lock(runtime, exclusive=True):
            exe = folder / portable.BUNDLE.binary(f"usdb-downloader-v{number}")
            with marker.open("rb") as stream:
                expected = stream.read(portable.MAX_INVENTORY_BYTES + 1)
            if len(expected) > portable.MAX_INVENTORY_BYTES:
                continue
            actual, files, folders = portable.inventory(runtime, exe)
            # Require a full match before starting. After the EXE is gone,
            # every remaining entry must still match its packaged checksum.
            if exe in files:
                if actual != expected:
                    continue
            elif not set(actual.splitlines()) <= set(expected.splitlines()):
                continue
            # Unlink the EXE first (Windows locks it while running). Never
            # recursively delete a folder that might have gained new files.
            for path in files:
                path.unlink()
            for directory in reversed(folders):
                if directory != runtime:
                    directory.rmdir()
            marker.unlink()
            runtime.rmdir()


def _show_version(folder: Path, number: str) -> None:
    """Correct the version that the Windows settings show for the installed app."""
    if winreg is None:
        return
    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        r"Software\Microsoft\Windows\CurrentVersion\Uninstall\usdb-downloader_is1",
        access=winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE,
    ) as key:
        # An unpacked copy elsewhere must not change the installed one.
        if Path(winreg.QueryValueEx(key, "InstallLocation")[0]) == folder:
            winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, number)


def install(
    release: Release, on_progress: Callable[[str, float | None], None] | None = None
) -> None:
    """Stage a fresh runtime and retain the previous version for rollback."""
    exe = Path(sys.executable)
    if (
        not portable.RUNTIME
        or not release.digest
        or exe.name.lower() != portable.BUNDLE.binary()
    ):
        raise UpdateError("Run the original portable app to update in place.")
    folder = exe.parent
    previous = version("usdb-downloader")
    backup = folder / portable.BUNDLE.binary(f"usdb-downloader-v{previous}")
    destination = folder / portable.runtime_name(release.tag)
    if any(p.exists(follow_symlinks=False) for p in (backup, destination)):
        raise UpdateError("Update files exist. Install a fresh copy from GitHub.")

    with staging_directory(folder) as stage:
        archive = stage / portable.BUNDLE.archive
        url = (
            f"https://github.com/{_REPO}/releases/download/{release.tag}/{archive.name}"
        )
        download_verified(url, archive, release.digest, on_progress)
        if on_progress:
            on_progress("Unpacking", None)
        runtime = _unpack(archive, stage, release.tag)
        # Windows locks loaded files. Leave the old runtime where it is and
        # rename the running executable instead of trying to overwrite it.
        new_exe = stage / portable.BUNDLE.binary()
        try:
            runtime.rename(destination)
            # POSIX rename can overwrite a file created during the download.
            if backup.exists(follow_symlinks=False):
                raise UpdateError("Backup already exists. Update cancelled.")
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

    with suppress(OSError):
        _show_version(folder, release.tag[1:])
    with suppress(OSError):
        _remove_older(folder, previous)
