import hashlib
import json
import math
import shutil
import subprocess
import zlib
from io import BytesIO, StringIO
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from mutagen.id3 import ID3, TXXX
from mutagen.mp4 import MP4, MP4FreeForm
from rich.console import Console as RichConsole

from usdb_downloader import audio_tags, media_pair, replaygain
from usdb_downloader.app import App
from usdb_downloader.console import Console
from usdb_downloader.youtube_downloader import YoutubeDownloader

if TYPE_CHECKING:
    from pathlib import Path


def _encode(path: Path, signal: str, *, movflags: str = "+faststart") -> None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg and ffprobe are required")
    codec = "aac" if path.suffix == ".m4a" else "libmp3lame"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            f"aevalsrc={signal}:s=48000:d=2",
            "-f",
            "lavfi",
            "-i",
            "color=red:s=16x16:d=0.04",
            "-map",
            "0:a",
            "-map",
            "1:v",
            "-ac",
            "2",
            "-c:a",
            codec,
            "-b:a",
            "192k",
            "-c:v",
            "png",
            "-disposition:v",
            "attached_pic",
            "-metadata",
            "title=Keep me",
            "-metadata",
            "artist=Test",
            "-metadata",
            "comment=Keep this too",
            *(["-movflags", movflags] if path.suffix == ".m4a" else []),
            str(path),
        ],
        check=True,
        timeout=30,
    )


def _probe(path: Path) -> dict[str, Any]:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_packets",
            "-show_data_hash",
            "sha256",
            "-show_entries",
            "packet=stream_index,pts,dts,duration,data_hash:"
            "stream=codec_name,start_time,duration,time_base:stream_side_data=side_data_type:"
            "format=duration,start_time:format_tags",
            "-of",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return json.loads(result.stdout)


@pytest.mark.parametrize(
    ("flags", "safe"),
    [
        ("+skip_trailer", False),
        ("+default_base_moof", False),
        ("+default_base_moof+skip_trailer", True),
    ],
)
def test_fragmented_m4a_offsets(tmp_path: Path, flags: str, safe: bool) -> None:
    audio = tmp_path / "fragmented.m4a"
    _encode(
        audio, "0.1*sin(2*PI*440*t)", movflags="+empty_moov+frag_every_frame" + flags
    )
    original = audio.read_bytes()
    assert original.count(b"moof") > 1
    assert (b"tfra" in original) == ("skip_trailer" not in flags)
    before = _probe(audio)
    if safe:
        replaygain.stage(audio, tmp_path)
        assert "replaygain_track_gain" in _probe(audio)["format"]["tags"]
    else:
        with pytest.raises(replaygain.ReplayGainError):
            replaygain.stage(audio, tmp_path)
        assert audio.read_bytes() == original
    assert _probe(audio)["packets"] == before["packets"]


@pytest.mark.parametrize("previously_tagged", [False, True])
def test_m4a_without_original_metadata_is_visible_to_ffmpeg(
    tmp_path: Path, previously_tagged: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    audio = tmp_path / "bare.m4a"
    _encode(audio, "0.1*sin(2*PI*440*t)")
    # Replace the metadata box with equal-sized padding, keeping all offsets.
    data = audio.read_bytes()
    assert data.count(b"udta") == 1
    audio.write_bytes(data.replace(b"udta", b"free", 1))
    if previously_tagged:
        # Mutagen creates the first udta ahead of trak, invisible to FFmpeg.
        mp4: Any = MP4(audio)
        mp4.add_tags()
        mp4["----:com.apple.iTunes:replaygain_track_gain"] = [MP4FreeForm(b"-3.50 dB")]
        mp4["----:com.apple.iTunes:replaygain_track_peak"] = [MP4FreeForm(b"0.90")]
        mp4.save()
        monkeypatch.setattr(
            replaygain, "_measure", MagicMock(side_effect=AssertionError)
        )
    original = audio.read_bytes()
    before = _probe(audio)
    assert not replaygain.inspect(audio).ready
    directory = tmp_path / "stage"
    directory.mkdir()
    tagged, gain = replaygain.stage(audio, directory)
    after = _probe(tagged)
    assert audio.read_bytes() == original
    assert after["packets"] == before["packets"]
    assert gain == after["format"]["tags"]["replaygain_track_gain"]
    assert float(after["format"]["tags"]["replaygain_track_peak"]) > 0
    if previously_tagged:
        assert gain == "-3.50 dB"
    assert replaygain.inspect(tagged).ready
    assert replaygain.stage(tagged, tmp_path) == (tagged, None)


def test_preserves_distinct_id3v1_footer(tmp_path: Path) -> None:
    audio = tmp_path / "legacy.mp3"
    _encode(audio, "0.1*sin(2*PI*440*t)")
    footer = b"TAGLegacy title".ljust(128, b"\0")
    with audio.open("ab") as stream:
        stream.write(footer)
    replaygain.stage(audio, tmp_path)
    assert audio.read_bytes().endswith(footer)
    tags = _probe(audio)["format"]["tags"]
    assert tags["title"] == "Keep me"
    assert "replaygain_track_gain" in tags


@pytest.mark.parametrize("ext", [".m4a", ".mp3"])
@pytest.mark.parametrize("amplitude", [0.02, 0.8])
def test_normalization_preserves_packets_timing_and_artwork(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ext: str, amplitude: float
) -> None:
    audio = tmp_path / f"Song [1] 100%{ext}"
    _encode(audio, f"{amplitude}*sin(2*PI*1000*t)")
    before = _probe(audio)
    original = audio.read_bytes()
    directory = tmp_path / "stage"
    directory.mkdir()
    tagged, staged_gain = replaygain.stage(audio, directory)
    assert audio.read_bytes() == original
    after = _probe(tagged)
    tags = after["format"]["tags"]
    assert staged_gain == tags["replaygain_track_gain"]
    gain = float(tags.pop("replaygain_track_gain").removesuffix(" dB"))
    peak = float(tags.pop("replaygain_track_peak"))
    assert gain > 0 if amplitude < 0.1 else gain < 0
    assert peak * 10 ** (gain / 20) <= 1
    assert tags["title"] == "Keep me"
    assert len(before["streams"]) == 2
    assert len(before["packets"]) > 50
    assert all("data_hash" in packet for packet in before["packets"])
    # Some ffprobe builds also export these tags as audio stream side data.
    for data in after["streams"][0].pop("side_data_list", []):
        assert data["side_data_type"] == "Replay Gain"
    assert before == after

    measured = _playback_levels(tagged, gain)
    assert float(measured["input_i"]) == pytest.approx(-18, abs=0.2)
    measure = MagicMock(side_effect=AssertionError("Repeated scan"))
    monkeypatch.setattr(replaygain, "_measure", measure)
    updated = tagged.read_bytes()
    assert replaygain.stage(tagged, tmp_path) == (tagged, None)
    assert tagged.read_bytes() == updated
    assert not measure.called


def _playback_levels(tagged: Path, gain: float) -> dict[str, str]:
    """Independently meter decoded audio with the tagged gain applied."""
    result = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-i",
            str(tagged),
            "-vn",
            "-af",
            f"volume={gain}dB,loudnorm=print_format=json",
            "-f",
            "null",
            "-",
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    report = result.stderr[result.stderr.rindex(b"{") : result.stderr.rindex(b"}") + 1]
    return json.loads(report)


@pytest.mark.parametrize("ext", [".m4a", ".mp3"])
def test_peak_caps_gain_for_transient(tmp_path: Path, ext: str) -> None:
    audio = tmp_path / f"transient{ext}"
    _encode(audio, r"if(between(t\,0.5\,0.502)\,0.95\,0.005)*sin(2*PI*1000*t)")
    replaygain.stage(audio, tmp_path)
    tags = _probe(audio)["format"]["tags"]
    gain = float(tags["replaygain_track_gain"].split()[0])
    peak_db = 20 * math.log10(float(tags["replaygain_track_peak"]))
    assert gain + peak_db == pytest.approx(-0.1, abs=0.001)
    measured = _playback_levels(audio, gain)
    assert float(measured["input_tp"]) <= 0
    assert float(measured["input_i"]) < -18


@pytest.mark.parametrize("ext", [".m4a", ".mp3"])
def test_oversized_metadata_rejected_before_loading_artwork(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ext: str
) -> None:
    audio = tmp_path / f"song{ext}"
    _encode(audio, "0.1*sin(2*PI*440*t)")
    original = audio.read_bytes()
    # Exercise the limit with a small, real embedded picture.
    monkeypatch.setattr(audio_tags, "MAX_TAG_BYTES", 64)
    loader = "MP4Tags" if ext == ".m4a" else "ID3"
    monkeypatch.setattr(audio_tags, loader, MagicMock(side_effect=AssertionError))
    with pytest.raises(replaygain.ReplayGainError):
        replaygain.stage(audio, tmp_path)
    assert audio.read_bytes() == original


def test_meter_keeps_only_the_end_of_long_diagnostics() -> None:
    stream = BytesIO(b"x" * 100_000 + b"Summary: final")
    tail = replaygain._stderr_tail(stream)
    assert len(tail) <= 8192
    assert tail.endswith(b"Summary: final")


@pytest.mark.parametrize(("version", "flags"), [(3, 0x80), (4, 0x09)])
def test_compressed_id3_frames_are_rejected_before_expansion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: int, flags: int
) -> None:
    audio = tmp_path / "compressed.mp3"
    payload = (64).to_bytes(4) + zlib.compress(bytes(64))
    frame = b"TIT2" + len(payload).to_bytes(4) + flags.to_bytes(2) + payload
    header = b"ID3" + bytes([version, 0, 0]) + len(frame).to_bytes(4)
    audio.write_bytes(header + frame)
    monkeypatch.setattr(zlib, "decompress", MagicMock(side_effect=AssertionError))

    with pytest.raises(audio_tags.MutagenError, match="Compressed ID3"):
        audio_tags.read(audio)


def test_oversized_extended_id3_header_rejected(tmp_path: Path) -> None:
    audio = tmp_path / "extended.mp3"
    # A corrupt ID3v2.3 extended header must be rejected before the large read.
    size = (audio_tags.MAX_TAG_BYTES + 1).to_bytes(4)
    audio.write_bytes(b"ID3\x03\x00\x40\0\0\0\x04" + size)
    with pytest.raises(audio_tags.MutagenError, match="Oversized metadata read"):
        audio_tags.read(audio)


@pytest.mark.parametrize("ext", [".m4a", ".mp3"])
def test_corrupt_audio_is_untouched(tmp_path: Path, ext: str) -> None:
    audio = tmp_path / f"broken{ext}"
    audio.write_bytes(b"not audio")
    with pytest.raises(replaygain.ReplayGainError):
        replaygain.stage(audio, tmp_path)
    assert audio.read_bytes() == b"not audio"


def test_padding_after_the_last_frame_does_not_block_tagging(tmp_path: Path) -> None:
    audio = tmp_path / "padded.mp3"
    _encode(audio, "0.1*sin(2*PI*440*t)")
    with audio.open("ab") as stream:
        stream.write(bytes(4000))
    _, gain = replaygain.stage(audio, tmp_path)
    assert gain is not None


def test_silence_is_not_given_an_extreme_boost(tmp_path: Path) -> None:
    audio = tmp_path / "quiet.m4a"
    _encode(audio, "0")
    original = audio.read_bytes()
    with pytest.raises(replaygain.ReplayGainError):
        replaygain.stage(audio, tmp_path)
    assert audio.read_bytes() == original


def test_partial_metadata_write_only_affects_private_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    audio = tmp_path / "song.mp3"
    _encode(audio, "0.1*sin(2*PI*440*t)")
    original = audio.read_bytes()
    directory = tmp_path / "stage"
    directory.mkdir()

    def interrupted(tags: object, path: Path, **kwargs: object) -> None:
        path.write_bytes(b"partial")
        raise OSError("Disk full")

    monkeypatch.setattr(ID3, "save", interrupted)
    with pytest.raises(replaygain.ReplayGainError):
        replaygain.stage(audio, directory)
    assert audio.read_bytes() == original
    assert (directory / audio.name).read_bytes() == b"partial"


@pytest.mark.parametrize("ext", [".m4a", ".mp3"])
@pytest.mark.parametrize("peak", ["0.9", "NaN", "0", ""])
def test_existing_track_tags(tmp_path: Path, ext: str, peak: str) -> None:
    audio = tmp_path / f"tagged{ext}"
    _encode(audio, "0.1*sin(2*PI*440*t)")
    values = {"REPLAYGAIN_TRACK_GAIN": "+1.25 dB", "REPLAYGAIN_ALBUM_GAIN": "2 dB"}
    if peak:
        values["REPLAYGAIN_TRACK_PEAK"] = peak
    if ext == ".m4a":
        mp4: Any = MP4(audio)
        for key, value in values.items():
            mp4[f"----:com.apple.iTunes:{key}"] = [MP4FreeForm(value.encode())]
        mp4.save()
    else:
        id3: Any = ID3(audio)
        for key, value in values.items():
            id3.add(TXXX(encoding=0, desc=key, text=value))
        id3.save(v2_version=3)
    original = audio.read_bytes()
    replaygain.stage(audio, tmp_path)
    tags = _probe(audio)["format"]["tags"]
    assert tags["REPLAYGAIN_ALBUM_GAIN"] == "2 dB"
    if peak == "0.9":
        assert audio.read_bytes() == original
    else:
        assert "REPLAYGAIN_TRACK_GAIN" not in tags
        assert float(tags["replaygain_track_peak"]) > 0
    if ext == ".mp3":
        assert audio.read_bytes()[:4] == b"ID3\x03"


@pytest.mark.asyncio
@pytest.mark.parametrize("ext", [".m4a", ".mp3"])
@pytest.mark.parametrize("cached", [True, False])
async def test_normalize_once_and_reuse_pair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ext: str, cached: bool
) -> None:
    output = tmp_path / "output"
    base = output / "Song" / "Song"
    source = tmp_path / "Song.txt"
    source.write_text("#VIDEO:v=dQw4w9WgXcQ\n#GAP:123\n", encoding="utf-8")
    messages = StringIO()
    console = Console(enabled=True)
    console._console = RichConsole(file=messages, force_interactive=False, width=100)
    app = App(tmp_path, output, console)
    settings = YoutubeDownloader.media_settings("dQw4w9WgXcQ")

    def download(output_path: Path, **kwargs: object) -> Path:
        audio = output_path.with_suffix(ext)
        _encode(audio, "0.02*sin(2*PI*440*t)")
        output_path.with_suffix(".mp4").write_bytes(b"video")
        return audio

    if cached:
        # A previous downloader run predating ReplayGain.
        source.with_suffix(".jpg").write_bytes(b"broken cover")
        base.parent.mkdir(parents=True)
        staged = tmp_path / "old" / "Song"
        staged.parent.mkdir()
        staged.with_suffix(".txt").write_bytes(b"old")
        media_pair.publish(staged, download(staged), base.parent, settings)
    fetch = AsyncMock(side_effect=download)
    app._youtube_downloader.extract_pair = AsyncMock(return_value=({}, {}))
    app._youtube_downloader.download_audio = fetch
    app._youtube_downloader.download_video = AsyncMock()
    measure = MagicMock(wraps=replaygain._measure)
    monkeypatch.setattr(replaygain, "_measure", measure)
    await app.run()
    audio = base.with_suffix(ext)
    record = media_pair.verified_pair(base, settings)
    assert record and record.audio == audio
    probe = _probe(audio)
    gain = probe["format"]["tags"]["replaygain_track_gain"]
    image = base.with_suffix(".png").read_bytes()
    assert [p["data_hash"] for p in probe["packets"] if p["stream_index"] == 1] == [
        f"SHA256:{hashlib.sha256(image).hexdigest()}"
    ]
    first = messages.getvalue()
    assert first.index("Checking ReplayGain") < first.index("Analyzing loudness")
    assert first.index("Analyzing loudness") < first.index("Saving song files")
    assert first.index("Saving song files") < first.index(
        f"ReplayGain tags written ({gain})"
    )
    assert "ReplayGain already present" not in first
    song = base.with_suffix(".txt").read_text(encoding="utf-8")
    assert "#GAP:123" in song
    assert "#COVER:Song.png" in song
    assert "Search for cover" not in first
    original = {p.name: p.read_bytes() for p in base.parent.iterdir()}
    await app.run()
    second = messages.getvalue()[len(first) :]
    assert "ReplayGain already present" in second
    assert "Analyzing loudness" not in second
    assert "ReplayGain tags written" not in second
    assert {p.name: p.read_bytes() for p in base.parent.iterdir()} == original
    assert fetch.await_count == (0 if cached else 1)
    assert measure.call_count == 1
