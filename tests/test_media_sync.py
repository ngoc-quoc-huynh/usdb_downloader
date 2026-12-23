from __future__ import annotations

import json
import shutil
import subprocess
import sys
from array import array
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import MagicMock

import pytest
from yt_dlp import YoutubeDL

from usdb_downloader.encoding_progress import EncodingProgress
from usdb_downloader.youtube_downloader import YoutubeDownloader

if TYPE_CHECKING:
    from collections.abc import Mapping


def run_ffmpeg(*args: str) -> bytes:
    return subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", *args],
        check=True,
        capture_output=True,
        timeout=120,
    ).stdout


def probe(path: Path) -> dict[str, Any]:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return cast("dict[str, Any]", json.loads(result.stdout))


def video_timestamps(path: Path) -> list[float]:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_frames",
            "-show_entries",
            "frame=best_effort_timestamp_time",
            "-of",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    data = cast("dict[str, Any]", json.loads(result.stdout))
    return [float(frame["best_effort_timestamp_time"]) for frame in data["frames"]]


def postprocess(path: Path, opts: Mapping[str, Any]) -> Path:
    with YoutubeDL(cast("Any", dict(opts))) as downloader:
        info = downloader.post_process(
            str(path),
            {
                "id": "offline",
                "title": "offline",
                "ext": path.suffix[1:],
                "duration": 1,
            },
        )
    return Path(cast("str", cast("dict[str, Any]", info)["filepath"]))


def test_offline_media_conversion_preserves_sync(tmp_path: Path) -> None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg and ffprobe are required")
    encoders = subprocess.run(
        ["ffmpeg", "-hide_banner", "-encoders"],
        check=True,
        capture_output=True,
        timeout=30,
    ).stdout
    for encoder in (b"libvpx-vp9", b"libx265", b"libmp3lame", b"libopus", b" aac "):
        if encoder not in encoders:
            pytest.skip(
                f"Required FFmpeg encoder unavailable: {encoder.decode().strip()}"
            )

    video = tmp_path / "video.webm"
    audio = tmp_path / "audio.m4a"
    fallback = tmp_path / "fallback.webm"
    run_ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "color=black:s=64x64:r=24:d=1.25",
        "-vf",
        "drawbox=x=0:y=0:w=iw:h=ih:color=white:t=fill:enable='gte(t,0.5)'",
        "-c:v",
        "libvpx-vp9",
        "-y",
        str(video),
    )
    run_ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=1000:sample_rate=48000:duration=0.3",
        "-af",
        "adelay=500:all=1,apad",
        "-t",
        "1.25",
        "-c:a",
        "aac",
        "-y",
        str(audio),
    )
    run_ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=1000:sample_rate=48000:duration=0.3",
        "-af",
        "adelay=500:all=1,apad",
        "-t",
        "1.25",
        "-c:a",
        "libopus",
        "-y",
        str(fallback),
    )
    original_audio = audio.read_bytes()
    original_times = video_timestamps(video)
    report = MagicMock()
    encoding = EncodingProgress(tmp_path / "progress.log", report)
    opts = YoutubeDownloader._DEFAULT_VIDEO_OPTS
    try:
        converted_video = postprocess(
            video,
            {
                **opts,
                "postprocessor_args": encoding.arguments(opts["postprocessor_args"]),
                **YoutubeDownloader._progress_hooks("video", report, encoding),
            },
        )
    finally:
        encoding.stop()
    report.assert_any_call("video", "encoding", None, None, None)
    assert any(
        event.args[1] == "encoding" and event.args[2] is not None
        for event in report.call_args_list
    )
    converted_audio = postprocess(audio, YoutubeDownloader._DEFAULT_AUDIO_OPTS)
    converted_fallback = postprocess(fallback, YoutubeDownloader._DEFAULT_AUDIO_OPTS)

    video_streams = probe(converted_video)["streams"]
    assert len(video_streams) == 1
    assert video_streams[0]["codec_name"] == "hevc"
    assert video_streams[0]["codec_type"] == "video"
    assert abs(float(video_streams[0]["start_time"])) <= 0.001
    assert abs(float(video_streams[0]["duration"]) - 1.25) <= 0.002
    assert converted_audio.suffix == ".m4a"
    assert converted_audio.read_bytes() == original_audio
    assert probe(converted_audio)["streams"][0]["codec_name"] == "aac"
    assert converted_fallback.suffix == ".mp3"
    fallback_stream = probe(converted_fallback)["streams"][0]
    assert fallback_stream["codec_name"] == "mp3"
    assert int(fallback_stream["bit_rate"]) == 192000
    mp4 = converted_video.read_bytes()
    assert mp4.index(b"moov") < mp4.index(b"mdat")

    frames = run_ffmpeg(
        "-i", str(converted_video), "-f", "rawvideo", "-pix_fmt", "gray", "-"
    )
    frame_size = 64 * 64
    timestamps = video_timestamps(converted_video)
    assert timestamps == pytest.approx(original_times, abs=0.001)
    assert len(frames) == len(timestamps) * frame_size
    flash = next(t for i, t in enumerate(timestamps) if frames[i * frame_size] > 200)
    assert abs(flash - 0.5) <= 0.05
    for converted in (converted_audio, converted_fallback):
        pcm = run_ffmpeg(
            "-i", str(converted), "-f", "s16le", "-ac", "1", "-ar", "48000", "-"
        )
        samples = array("h", pcm)
        if sys.byteorder != "little":
            samples.byteswap()
        tone = next(i / 48000 for i, sample in enumerate(samples) if abs(sample) > 1500)
        assert abs(tone - flash) <= 0.02
