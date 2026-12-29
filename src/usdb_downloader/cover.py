"""Use local cover art without guessing a release or changing the audio."""

import stat
import subprocess
from pathlib import Path
from typing import Any

from mutagen import MutagenError
from mutagen.id3 import PictureType

from usdb_downloader import audio_tags
from usdb_downloader.portable import tool

_SUFFIXES = (".jpg", ".jpeg", ".png")


def _embedded(audio: Path) -> bytes | None:
    tags, atoms = audio_tags.read(audio)
    if atoms is not None:
        pictures: list[bytes] = tags.get("covr", [])
        return pictures[0] if len(pictures) == 1 else None
    frames: list[Any] = tags.getall("APIC")
    fronts = [frame for frame in frames if frame.type == PictureType.COVER_FRONT]
    if len(fronts) == 1:
        return fronts[0].data
    if len(frames) == 1 and frames[0].type == PictureType.OTHER:
        return frames[0].data
    return None


def _image_suffix(data: bytes) -> str | None:
    if len(data) > audio_tags.MAX_IMAGE_BYTES:
        return None
    if data.startswith(b"\xff\xd8\xff"):
        suffix, codec = ".jpg", "mjpeg"
    elif data.startswith(b"\x89PNG\r\n\x1a\n"):
        suffix, codec = ".png", "png"
    else:
        return None
    # Decode one bounded image to validate it, then keep the original bytes.
    result = subprocess.run(
        [
            tool("ffmpeg"),
            "-v",
            "error",
            "-xerror",
            "-abort_on",
            "empty_output",
            "-f",
            "image2pipe",
            "-c:v",
            codec,
            "-max_pixels",
            "16777216",
            "-threads",
            "1",
            "-i",
            "pipe:0",
            "-frames:v",
            "1",
            "-f",
            "null",
            "-",
        ],
        input=data,
        stderr=subprocess.DEVNULL,
        timeout=10,
    )
    return suffix if result.returncode == 0 else None


def find(source: Path, audio: Path, base: Path) -> tuple[Path | None, bytes | None]:
    """Return the cover path and bytes to save, if a new image is needed."""
    for suffix in _SUFFIXES:
        target = Path(f"{base}{suffix}")
        try:
            info = target.lstat()
        except OSError:
            continue
        if stat.S_ISREG(info.st_mode) and info.st_size:
            return target, None
    for suffix in _SUFFIXES:
        candidate = source.with_suffix(suffix)
        if not candidate.is_file(follow_symlinks=False):
            continue
        try:
            with candidate.open("rb") as stream:
                data = stream.read(audio_tags.MAX_IMAGE_BYTES + 1)
            if ext := _image_suffix(data):
                return Path(f"{base}{ext}"), data
        except OSError, subprocess.TimeoutExpired:
            continue
    try:
        embedded = _embedded(audio)
        if embedded and (ext := _image_suffix(embedded)):
            return Path(f"{base}{ext}"), embedded
    except MutagenError, OSError, ValueError, subprocess.TimeoutExpired:
        pass  # Artwork is optional. The CLI offers a manual search instead.
    return None, None


def save(path: Path, data: bytes) -> None:
    # Never overwrite user artwork, including on drives without hard links.
    stream = path.open("xb")
    try:
        with stream:
            stream.write(data)
    except OSError:
        path.unlink(missing_ok=True)
        raise
