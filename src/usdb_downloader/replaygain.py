"""Measure the final encode once and stage track ReplayGain metadata for USDX."""

import re
import shutil
import subprocess
from typing import TYPE_CHECKING, Any

from mutagen import MutagenError
from mutagen.id3 import ID3, TXXX, ID3NoHeaderError
from mutagen.mp4 import MP4, MP4FreeForm
from mutagen.mp4._atom import AtomError, Atoms

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

_GAIN = "replaygain_track_gain"
_PEAK = "replaygain_track_peak"
_ITUNES = "----:com.apple.iTunes:"


class ReplayGainError(Exception):
    """Audio could not be measured or safely tagged."""


def _measure(audio: Path) -> tuple[str, str]:
    result = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-nostats",
            "-protocol_whitelist",
            "file",
            "-f",
            "mov" if audio.suffix.lower() == ".m4a" else "mp3",
            "-threads",
            "1",
            "-i",
            str(audio.absolute()),
            "-map",
            "0:a:0",
            "-filter_threads",
            "1",
            "-af",
            "ebur128=peak=sample+true:dualmono=true:framelog=verbose",
            "-f",
            "null",
            "-",
        ],
        stderr=subprocess.PIPE,
        check=True,
        timeout=300,
    )
    # Read only the final filter summary, never a field from input metadata.
    _, marker, summary = result.stderr.rpartition(b"Summary:")
    integrated = re.search(rb"Integrated loudness:\s+I:\s+(-?[\d.]+) LUFS", summary)
    peaks = re.findall(rb"(?:Sample|True) peak:\s+Peak:\s+(-?[\d.]+) dBFS", summary)
    if not marker or not integrated or len(peaks) != 2:
        raise ReplayGainError
    loudness = float(integrated[1])
    if loudness <= -70:  # Below the R128 absolute gate, e.g. silence.
        raise ReplayGainError
    peak = max(map(float, peaks))
    # FFmpeg rounds to tenths of a dB. Leave one step of headroom at the peak.
    gain = min(-18 - loudness, -0.1 - peak)
    return f"{gain:.2f} dB", f"{10 ** (peak / 20):.8f}"


def _read_tags(audio: Path) -> tuple[Any, str]:
    if audio.suffix.lower() == ".m4a":
        mp4 = MP4(audio)
        if mp4.tags is None:
            mp4.add_tags()
        return mp4.tags, _ITUNES
    try:
        tags = ID3(audio, translate=False)
    except ID3NoHeaderError:
        tags = ID3()
    return tags, "TXXX:"


def _track_keys(tags: Any, prefix: str) -> list[str]:
    return [
        key
        for key in tags
        if key.startswith(prefix) and key[len(prefix) :].lower() in (_GAIN, _PEAK)
    ]


def has_tags(audio: Path) -> bool:
    try:
        tags, prefix = _read_tags(audio)
        return _valid(tags, _track_keys(tags, prefix), prefix)
    except (MutagenError, ValueError) as error:
        raise ReplayGainError from error


def _valid(tags: Any, keys: list[str], prefix: str) -> bool:
    if len(keys) != 2:
        return False
    values: dict[str, str] = {}
    for key in keys:
        items = tags[key] if prefix == _ITUNES else tags[key].text
        if len(items) != 1:
            return False
        value = items[0]
        if isinstance(value, bytes):
            value = value.decode("ascii", errors="replace")
        values[key[len(prefix) :].lower()] = value
    gain = values.get(_GAIN, "")
    peak = values.get(_PEAK, "")
    return (
        re.fullmatch(r"[+-]?[0-9]{1,2}(?:\.[0-9]+)?(?: [dD][bB])?", gain) is not None
        and re.fullmatch(r"[0-9]{1,2}(?:\.[0-9]+)?", peak) is not None
        and float(peak) > 0
    )


def _no_padding(_: object) -> int:
    return 0


def _check_fragment_offsets(audio: Path) -> None:
    # Mutagen adjusts absolute data offsets in the first movie fragment only.
    # Growing the tags would leave later fragments pointing at the wrong bytes.
    with audio.open("rb") as stream:
        atoms: Any = Atoms(stream)
        fragments = (atom for atom in atoms.atoms if atom.name == b"moof")
        next(fragments, None)
        for fragment in fragments:
            for header in fragment.findall(b"tfhd", recursive=True):
                stream.seek(header.offset + header.length - header.datalength)
                if int.from_bytes(stream.read(4)) & 1:  # base-data-offset-present
                    raise ReplayGainError


def _save_id3(tags: Any, staged: Path) -> None:
    # Mutagen otherwise rebuilds the legacy footer from the ID3v2 fields.
    with staged.open("rb") as stream:
        stream.seek(-128, 2)
        footer = stream.read(128)
    version = 3 if tags.version[:2] == (2, 3) else 4
    tags.save(staged, v2_version=version, padding=_no_padding)
    if footer.startswith(b"TAG"):
        with staged.open("r+b") as stream:
            stream.seek(-128, 2)
            stream.write(footer)


def stage(
    audio: Path, directory: Path, *, on_analyze: Callable[[], None] | None = None
) -> tuple[Path, str | None]:
    """Return the audio path and newly staged gain, or None for existing tags."""
    if audio.suffix.lower() not in (".m4a", ".mp3") or not audio.is_file(
        follow_symlinks=False
    ):
        raise ReplayGainError
    try:
        tags, prefix = _read_tags(audio)
        keys = _track_keys(tags, prefix)
        if _valid(tags, keys, prefix):
            return audio, None
        if prefix == _ITUNES:
            _check_fragment_offsets(audio)
        if on_analyze:
            on_analyze()
        gain, peak = _measure(audio)
        staged = directory / audio.name
        if staged != audio:
            shutil.copy(audio, staged)
        for key in keys:
            del tags[key]
        values = ((_GAIN, gain), (_PEAK, peak))
        if prefix == _ITUNES:
            for name, value in values:
                tags[prefix + name] = [MP4FreeForm(value.encode("ascii"))]
            tags.save(staged, padding=_no_padding)
        else:
            for name, value in values:
                tags.add(TXXX(encoding=0, desc=name, text=value))
            _save_id3(tags, staged)
        return staged, gain
    except (
        AtomError,
        MutagenError,
        subprocess.SubprocessError,
        ValueError,
        OSError,
    ) as exc:
        raise ReplayGainError from exc
