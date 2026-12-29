"""Build and smoke-test the native portable archive."""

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

from usdb_downloader.portable import BUNDLE, MACOS, runtime_name
from usdb_downloader.updates import download_verified

_TAG = f"v{version('usdb-downloader')}"
_FFMPEG_URL = (
    "https://github.com/GyanD/codexffmpeg/releases/download/9.1/"
    "ffmpeg-9.1-essentials_build.zip"
)
_FFMPEG_SHA256 = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"


def freeze(root: Path, tag: str, script: str, *options: str) -> Path:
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
            *options,
            str(Path(script).resolve()),
        ],
        check=True,
    )
    return root / "usdb-downloader"


def windows_ffmpeg(runtime: Path, work: Path) -> None:
    archive = work / "ffmpeg.zip"
    download_verified(_FFMPEG_URL, archive, f"sha256:{_FFMPEG_SHA256}")
    with ZipFile(archive) as bundle:
        for name in ("bin/ffmpeg.exe", "bin/ffprobe.exe", "LICENSE"):
            target = "licenses/FFmpeg.txt" if name == "LICENSE" else Path(name).name
            with (
                bundle.open(f"ffmpeg-9.1-essentials_build/{name}") as source,
                (runtime / target).open("wb") as dest,
            ):
                shutil.copyfileobj(source, dest)


def copy_notices(runtime: Path) -> None:
    for name in ("LICENSE", "README.md"):
        shutil.copy(name, runtime)
    licenses = runtime / "licenses"
    licenses.mkdir()
    python = Path(sysconfig.get_path("stdlib")) / "LICENSE.txt"
    if not python.is_file():
        python = Path(sys.base_prefix) / "LICENSE.txt"
    shutil.copy(python, licenses / "Python.txt")
    for dist in distributions():
        for file in dist.files or ():
            if file.parts[0].endswith(".dist-info") and file.name.upper().startswith(
                ("LICENSE", "COPYING", "NOTICE")
            ):
                target = licenses / file
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(str(file.locate()), target)


def build(work: Path) -> None:
    options: list[str] = []
    ffmpeg = None
    if BUNDLE == MACOS:
        prefix = subprocess.check_output(["brew", "--prefix", "ffmpeg"], text=True)
        ffmpeg = Path(prefix.strip())
        # Collect the Homebrew dylibs and rewrite their paths for the bundle.
        for tool in ("ffmpeg", "ffprobe"):
            options.extend(["--add-binary", f"{ffmpeg / 'bin' / tool}:."])
    app = freeze(work / "app", _TAG, "src/usdb_downloader/main.py", *options)
    runtime = app / runtime_name(_TAG)
    copy_notices(runtime)
    deno = next(
        f for f in distribution("deno").files or () if f.name == BUNDLE.binary("deno")
    )
    shutil.copy(str(deno.locate()), runtime)

    archive = work / BUNDLE.archive
    if ffmpeg is not None:
        for name in ("LICENSE.md", "COPYING.GPLv3"):
            shutil.copy(ffmpeg / name, runtime / "licenses")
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
        test = work / "test"
        with tarfile.open(archive) as tar:
            tar.extractall(test, filter="data")
        command = [sys.executable, "tests/portable.py", str(test.resolve())]
    else:
        windows_ffmpeg(runtime, work)
        shutil.make_archive(str(archive.with_suffix("")), "zip", app)
        test = freeze(work / "test", "v0.0.0", "tests/portable.py")
        command = [str(test / BUNDLE.binary()), str(archive)]

    subprocess.run(command, check=True, timeout=300)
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
