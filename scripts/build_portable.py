"""Build and smoke-test the native download."""

import os
import platform
import shutil
import subprocess
import sys
import sysconfig
import tarfile
from importlib.metadata import distribution, distributions, version
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from usdb_downloader.portable import (
    BUNDLE,
    MACOS,
    RUNTIME_MARKER,
    inventory,
    runtime_name,
)
from usdb_downloader.updates import download_verified

_TAG = f"v{version('usdb-downloader')}"
_FFMPEG_URL = (
    "https://github.com/GyanD/codexffmpeg/releases/download/9.1/"
    "ffmpeg-9.1-essentials_build.zip"
)
_FFMPEG_SHA256 = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"
_MISE_FFMPEG = "github:jellyfin/jellyfin-ffmpeg"
_NOTICES = ("LICENSE", "COPYING", "NOTICE")


def freeze(root: Path, tag: str, script: str) -> Path:
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--onedir",
            "--noupx",
            "--name",
            "usdb-downloader",
            "--contents-directory",
            runtime_name(tag),
            "--copy-metadata",
            "usdb-downloader",
            "--paths",
            "src",
            "--distpath",
            str(root),
            "--workpath",
            str(root / "build"),
            "--specpath",
            str(root),
            str(Path(script).resolve()),
        ],
        check=True,
    )
    return root / "usdb-downloader"


def windows_ffmpeg(runtime: Path, work: Path) -> None:
    archive = work / "ffmpeg.zip"
    download_verified(_FFMPEG_URL, archive, f"sha256:{_FFMPEG_SHA256}")
    files = {
        "bin/ffmpeg.exe": "ffmpeg.exe",
        "bin/ffprobe.exe": "ffprobe.exe",
        "LICENSE": "licenses/FFmpeg.txt",
        "README.txt": "licenses/FFmpeg-source.txt",
    }
    with ZipFile(archive) as bundle:
        for name, target in files.items():
            with (
                bundle.open(f"ffmpeg-9.1-essentials_build/{name}") as source,
                (runtime / target).open("wb") as dest,
            ):
                shutil.copyfileobj(source, dest)


def macos_ffmpeg(runtime: Path) -> None:
    """Add the FFmpeg locked in mise.lock, which needs no other libraries."""
    subprocess.run(["mise", "install", _MISE_FFMPEG], check=True)
    output = subprocess.check_output(["mise", "where", _MISE_FFMPEG], text=True)
    folder = Path(output.strip())
    for tool in ("ffmpeg", "ffprobe"):
        shutil.copy(folder / tool, runtime)
    shutil.copy("scripts/gpl-3.0.txt", runtime / "licenses/FFmpeg.txt")
    (runtime / "licenses/FFmpeg-source.txt").write_text(
        f"https://github.com/jellyfin/jellyfin-ffmpeg/tree/v{folder.name}\n"
    )


def copy_notices(runtime: Path) -> None:
    for name in ("LICENSE", "README.md"):
        shutil.copy(name, runtime)
    licenses = runtime / "licenses"
    licenses.mkdir()
    shutil.copy("scripts/ffmpeg-notices.txt", licenses / "FFmpeg-notices.txt")
    python = Path(sysconfig.get_path("stdlib")) / "LICENSE.txt"
    if not python.is_file():
        python = Path(sys.base_prefix) / "LICENSE.txt"
    shutil.copy(python, licenses / "Python.txt")
    for dist in distributions():
        for file in dist.files or ():
            if file.parts[0].endswith(".dist-info") and file.name.upper().startswith(
                _NOTICES
            ):
                target = licenses / file
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(str(file.locate()), target)


def windows_setup(app: Path, setup: Path) -> None:
    subprocess.run(
        [
            shutil.which("iscc") or r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
            "/Qp",
            f"/DVersion={_TAG[1:]}",
            f"/DApp={app.resolve()}",
            f"/O{setup.parent.resolve()}",
            f"/F{setup.stem}",
            "scripts/installer.iss",
        ],
        check=True,
    )


def build(work: Path) -> None:
    app = freeze(work / "app", _TAG, "src/usdb_downloader/main.py")
    runtime = app / runtime_name(_TAG)
    copy_notices(runtime)
    deno = next(
        f for f in distribution("deno").files or () if f.name == BUNDLE.binary("deno")
    )
    shutil.copy(str(deno.locate()), runtime)
    if BUNDLE == MACOS:
        macos_ffmpeg(runtime)
    else:
        windows_ffmpeg(runtime, work)
    digest, _, _ = inventory(runtime, app / BUNDLE.binary())
    (runtime / RUNTIME_MARKER).write_bytes(digest)

    archive = work / BUNDLE.archive
    if BUNDLE == MACOS:
        for exe in (
            app / BUNDLE.binary(),
            runtime / "ffmpeg",
            runtime / "ffprobe",
            runtime / "deno",
        ):
            subprocess.run(["codesign", "--verify", exe], check=True)
        with tarfile.open(archive, "w:gz", compresslevel=6) as tar:
            for entry in app.iterdir():
                tar.add(entry, arcname=entry.name)
    else:
        windows_setup(app, archive)

    test = freeze(work / "test", "v0.0.1", "tests/portable.py")
    subprocess.run([test / BUNDLE.binary(), archive], check=True, timeout=300)
    output = Path("dist") / archive.name
    archive.replace(output)
    print(f"Tested {output}")


if __name__ == "__main__":
    if (sys.platform, platform.machine()) not in {
        ("darwin", "arm64"),
        ("win32", "AMD64"),
    }:
        raise SystemExit("Build on Apple Silicon or Windows x64")
    if os.getenv("GITHUB_REF_TYPE") == "tag" and os.getenv("GITHUB_REF_NAME") != _TAG:
        raise SystemExit("Release tag does not match package version")
    Path("dist").mkdir(exist_ok=True)
    with TemporaryDirectory(dir="dist") as directory:
        build(Path(directory))
