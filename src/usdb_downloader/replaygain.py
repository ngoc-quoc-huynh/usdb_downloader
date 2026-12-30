"""Measure the final encode once and stage track ReplayGain metadata for USDX."""

import re
import shutil
import subprocess
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any, NamedTuple

from mutagen import MutagenError
from mutagen.id3 import TXXX
from mutagen.mp4 import MP4FreeForm
from mutagen.mp4._atom import AtomError, Atoms

from usdb_downloader import audio_tags
from usdb_downloader.portable import tool

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import IO

_GAIN = "replaygain_track_gain"
_PEAK = "replaygain_track_peak"
_ITUNES = "----:com.apple.iTunes:"


class ReplayGainError(Exception):
    """Audio could not be measured or safely tagged."""


def supports(audio: Path) -> bool:
    return audio.suffix.lower() in (".m4a", ".mp3")


def _stderr_tail(stream: IO[bytes]) -> bytes:
    # Drain even very long lines, retaining only the final two blocks.
    return b"".join(deque(iter(lambda: stream.read(4096), b""), maxlen=2))


def _run_meter(command: list[str]) -> bytes:
    with (
        subprocess.Popen(command, stderr=subprocess.PIPE) as process,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        assert process.stderr is not None
        tail = pool.submit(_stderr_tail, process.stderr)
        try:
            if process.wait(timeout=300):
                raise ReplayGainError
        finally:
            if process.poll() is None:
                process.kill()
        return tail.result()


def _measure(audio: Path) -> tuple[str, str]:
    diagnostics = _run_meter(
        [
            tool("ffmpeg"),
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
        ]
    )
    # Read only the final filter summary, never a field from input metadata.
    _, marker, summary = diagnostics.rpartition(b"Summary:")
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


def _visible(atoms: Any) -> bool:
    # FFmpeg ignores free-form MP4 tags until it has encountered a track.
    return atoms is None or (
        b"moov.udta" in atoms
        and atoms[b"moov.udta"].offset > atoms[b"moov.trak"].offset
    )


def _move_metadata_after_track(staged: Path) -> None:
    # Mutagen inserts a new udta at the start of moov. Rotate these sibling
    # boxes without changing moov's size or moving any audio data.
    with staged.open("r+b") as stream:
        atoms: Any = Atoms(stream)
        if _visible(atoms):
            return
        udta = atoms[b"moov.udta"]
        track = atoms[b"moov.trak"]
        length = track.offset + track.length - udta.offset
        if length > 2 * audio_tags.MAX_TAG_BYTES:
            raise ReplayGainError
        stream.seek(udta.offset)
        boxes = memoryview(stream.read(length))
        if len(boxes) != length:
            raise ReplayGainError
        stream.seek(udta.offset)
        stream.write(boxes[udta.length :])
        stream.write(boxes[: udta.length])


def _track_keys(tags: Any, prefix: str) -> list[str]:
    return [
        key
        for key in tags
        if key.startswith(prefix) and key[len(prefix) :].lower() in (_GAIN, _PEAK)
    ]


class TrackTags(NamedTuple):
    tags: Any
    atoms: Any
    prefix: str
    keys: list[str]
    gain: str | None

    @property
    def ready(self) -> bool:
        return self.gain is not None and _visible(self.atoms)


def inspect(audio: Path) -> TrackTags:
    try:
        tags, atoms = audio_tags.read(audio)
        prefix = _ITUNES if atoms is not None else "TXXX:"
        keys = _track_keys(tags, prefix)
        return TrackTags(tags, atoms, prefix, keys, _valid_gain(tags, keys, prefix))
    except (MutagenError, ValueError) as error:
        raise ReplayGainError from error


def _valid_gain(tags: Any, keys: list[str], prefix: str) -> str | None:
    if len(keys) != 2:
        return None
    values: dict[str, str] = {}
    for key in keys:
        items = tags[key] if prefix == _ITUNES else tags[key].text
        if len(items) != 1:
            return None
        value = items[0]
        if isinstance(value, bytes):
            value = value.decode("ascii", errors="replace")
        values[key[len(prefix) :].lower()] = value
    gain = values.get(_GAIN, "")
    peak = values.get(_PEAK, "")
    if (
        re.fullmatch(r"[+-]?[0-9]{1,2}(?:\.[0-9]+)?(?: [dD][bB])?", gain) is not None
        and re.fullmatch(r"[0-9]{1,2}(?:\.[0-9]+)?", peak) is not None
        and float(peak) > 0
    ):
        return gain
    return None


def _no_padding(_: object) -> int:
    return 0


def _check_fragment_offsets(audio: Path, atoms: Any) -> None:
    # The mfra seek index contains absolute offsets even with relative tfhd.
    if b"mfra" in atoms:
        raise ReplayGainError
    # Mutagen adjusts absolute data offsets in the first movie fragment only.
    # Growing the tags would leave later fragments pointing at the wrong bytes.
    with audio.open("rb") as stream:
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
    audio: Path,
    directory: Path,
    *,
    metadata: TrackTags | None = None,
    on_analyze: Callable[[], None] | None = None,
) -> tuple[Path, str | None]:
    """Return the audio path and newly staged gain, or None for existing tags."""
    if not supports(audio) or not audio.is_file(follow_symlinks=False):
        raise ReplayGainError
    try:
        metadata = metadata or inspect(audio)
        if metadata.ready:
            return audio, None
        tags, atoms, prefix, keys, existing = metadata
        staged = directory / audio.name
        if existing is not None:
            if staged != audio:
                shutil.copy(audio, staged)
            _move_metadata_after_track(staged)
            return staged, existing
        if atoms is not None:
            _check_fragment_offsets(audio, atoms)
        if on_analyze:
            on_analyze()
        gain, peak = _measure(audio)
        if staged != audio:
            shutil.copy(audio, staged)
        for key in keys:
            del tags[key]
        values = ((_GAIN, gain), (_PEAK, peak))
        if prefix == _ITUNES:
            for name, value in values:
                tags[prefix + name] = [MP4FreeForm(value.encode("ascii"))]
            tags.save(staged, padding=_no_padding)
            if not _visible(atoms):
                _move_metadata_after_track(staged)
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
