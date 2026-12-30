"""Upgrade a running test build, then exercise the installed CLI."""

import hashlib
import os
import re
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from usdb_downloader import updates
from usdb_downloader.portable import BUNDLE, MACOS, RUNTIME, RUNTIME_MARKER, inventory


def install(archive: Path) -> None:
    exe = Path(sys.executable)
    if not RUNTIME or RUNTIME.name != "runtime-v0.0.1":
        raise RuntimeError("Run only as the disposable test build")
    older = exe.with_name(BUNDLE.binary("usdb-downloader-v0.0.0"))
    older_runtime = exe.with_name("runtime-v0.0.0")
    older.touch()
    older_runtime.mkdir()
    digest, _, _ = inventory(older_runtime, older)
    (older_runtime / RUNTIME_MARKER).write_bytes(digest)
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    release = updates.Release(f"v{version('usdb-downloader')}", f"sha256:{digest}")
    previous = exe.stat().st_ino
    with (
        patch.object(updates, "version", return_value="0.0.1"),
        archive.open("rb") as source,
        patch.object(updates, "urlopen", return_value=source),
    ):
        updates.install(release)
    backup = exe.with_name(BUNDLE.binary("usdb-downloader-v0.0.1"))
    assert backup.stat().st_ino == previous
    assert exe.stat().st_ino != previous
    assert RUNTIME.is_dir()
    assert not older.exists()
    assert not older_runtime.exists()
    installed = exe.parent / f"runtime-{release.tag}"
    digest, _, _ = inventory(installed, exe)
    assert (installed / RUNTIME_MARKER).read_bytes() == digest


def check_macos(runtime: Path) -> None:
    """Hold the archive to the README, whatever macOS built it."""
    magic = {b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"}
    binaries: list[Path] = []
    # Path.rglob imports a module, which fails once the update replaced this EXE.
    for folder, _, names in runtime.walk():
        for name in names:
            file = folder / name
            if file.is_symlink():
                continue  # walk() lists links to folders as files.
            with file.open("rb") as stream:
                if stream.read(4) in magic:
                    binaries.append(file)
    for file in binaries:
        commands = subprocess.check_output(["otool", "-l", file], text=True)
        for line in commands.splitlines():
            if line.split()[:1] == ["minos"]:
                needs = line.split()[1]
                assert int(needs.split(".")[0]) <= 15, f"{file} needs macOS {needs}"


def check(bundle: Path, library: Path) -> None:
    runtime = bundle / f"runtime-v{version('usdb-downloader')}"
    cli = "usdb-downloader"
    path = os.defpath if BUNDLE == MACOS else os.environ["SYSTEMROOT"] + r"\System32"

    def run(program: str, *args: str) -> bytes:
        folder = bundle if program == cli else runtime
        return subprocess.run(
            [folder / BUNDLE.binary(program), *args],
            cwd=library,
            env={
                **os.environ,
                "PATH": path,
                "PYINSTALLER_RESET_ENVIRONMENT": "1",
            },
            check=True,
            stdout=subprocess.PIPE,
            timeout=60,
        ).stdout

    assert run(cli, "--version").decode().split()[-1] == runtime.name.removeprefix(
        "runtime-v"
    )
    if BUNDLE == MACOS:
        check_macos(runtime)
    licenses = runtime / "licenses"
    assert b"GNU GENERAL PUBLIC LICENSE" in (licenses / "FFmpeg.txt").read_bytes()
    assert b"https://github.com/" in (licenses / "FFmpeg-source.txt").read_bytes()
    notices = (licenses / "FFmpeg-notices.txt").read_bytes()
    options = run("ffmpeg", "-hide_banner", "-buildconf")
    libraries = set(re.findall(rb"--enable-(lib\w+)", options))
    assert libraries, "FFmpeg lists no libraries"
    missing = {name for name in libraries if name not in notices}
    assert not missing, f"FFmpeg-notices.txt lacks {missing}"
    run("deno", "--version")
    for script in ("core.min.js", "lib.min.js"):
        assert (runtime / "yt_dlp_ejs/yt/solver" / script).is_file(), script
    assert b"libx265" in run("ffmpeg", "-hide_banner", "-encoders")
    run(
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "sine=d=1",
        "main.m4a",
        "backing.mp3",
    )
    (library / "song.txt").write_text(
        "#TITLE:Test\n#ARTIST:Test\n#BPM:120\n#MP3:main.m4a\n#INSTRUMENTAL:backing.mp3\n"
    )
    run(cli, "--normalize-only", "-o", ".")
    run(cli, "--check", "-o", ".")
    run(cli, "--check", "--deep", "-o", ".")
    for track in ("main.m4a", "backing.mp3"):
        tags = run("ffprobe", "-v", "error", "-show_entries", "format_tags", track)
        assert b"replaygain_track_gain=" in tags.lower(), track
        assert b"replaygain_track_peak=" in tags.lower(), track


if __name__ == "__main__":
    install(Path(sys.argv[1]))
    with TemporaryDirectory(prefix="Karaoke library ") as directory:
        check(Path(sys.executable).parent, Path(directory))
