from __future__ import annotations

import asyncio
import errno
import os
from io import BytesIO
from itertools import pairwise
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from yt_dlp import YoutubeDL
from yt_dlp.extractor.youtube import YoutubeIE
from yt_dlp.networking import Response
from yt_dlp.networking.exceptions import HTTPError, RequestError, TransportError
from yt_dlp.postprocessor.ffmpeg import (
    FFmpegPostProcessor,
    FFmpegPostProcessorError,
)
from yt_dlp.utils import DownloadCancelled, DownloadError, ExtractorError

from usdb_downloader.encoding_progress import EncodingProgress
from usdb_downloader.youtube_downloader import (
    YoutubeDownloader,
    YoutubeDownloaderException,
)

if TYPE_CHECKING:
    from collections.abc import Generator

_LOGIN_HINT = (
    "Use --cookies-from-browser or --cookies for the authentication. "
    "See  https://github.com/yt-dlp/yt-dlp/wiki/FAQ  for how to manually pass cookies"
)
_COPYRIGHT_CLAIM = (
    "Video unavailable. This video contains content from Universal Music Group and "
    "Sony Music Publishing, one or more of whom have blocked it in your country on "
    "copyright grounds"
)
_AUDIO_STREAM = {
    "url": "https://example.invalid/audio.m4a",
    "ext": "m4a",
    "vcodec": "none",
    "acodec": "mp4a.40.2",
}
_VIDEO_STREAM = {
    "url": "https://example.invalid/video.webm",
    "ext": "webm",
    "height": 1080,
    "vcodec": "vp9",
    "acodec": "none",
}


@pytest.fixture
def youtube_downloader() -> YoutubeDownloader:
    return YoutubeDownloader()


@pytest.fixture
def mock_yt_dlp(video_id: str) -> Generator[MagicMock]:
    with patch("usdb_downloader.youtube_downloader.YoutubeDL") as mock:
        mock.return_value.extract_info.return_value = {"id": video_id}

        def finish_download(info: dict[str, str], *, download: bool) -> dict[str, str]:
            assert download and info["id"] == video_id
            opts = mock.call_args.args[0]
            template = opts["outtmpl"]
            path = Path(template % {"ext": opts["final_ext"]})
            path.write_bytes(b"finished")
            return info

        mock.return_value.process_ie_result.side_effect = finish_download
        yield mock


@pytest.fixture
def video_id() -> str:
    return "dQw4w9WgXcQ"


@pytest.fixture
def output_path(tmp_path: Path) -> Path:
    return tmp_path / "result"


@pytest.mark.parametrize("codec", ["aac", "mp4a.40.2", "mp4a.40.5", "mp4a.40.29"])
def test_audio_selector_accepts_native_aac(codec: str) -> None:
    formats = [
        {"format_id": "lower", "ext": "m4a", "acodec": "aac", "vcodec": "none"},
        {"format_id": "native", "ext": "m4a", "acodec": codec, "vcodec": "none"},
        {"format_id": "fallback", "ext": "webm", "acodec": "opus", "vcodec": "none"},
    ]
    with YoutubeDL({"quiet": True}) as ydl:
        select = ydl.build_format_selector(
            YoutubeDownloader._DEFAULT_AUDIO_OPTS["format"]
        )
        assert [fmt["format_id"] for fmt in select({"formats": formats})] == ["native"]


def test_audio_selector_rejects_non_aac_m4a_and_uses_fallback() -> None:
    formats = [
        {"format_id": "invalid", "ext": "m4a", "acodec": "mp4a.6B", "vcodec": "none"},
        {"format_id": "fallback", "ext": "webm", "acodec": "opus", "vcodec": "none"},
    ]
    with YoutubeDL({"quiet": True}) as ydl:
        select = ydl.build_format_selector(
            YoutubeDownloader._DEFAULT_AUDIO_OPTS["format"]
        )
        assert list(select({"formats": formats[:1]})) == []
        assert [fmt["format_id"] for fmt in select({"formats": formats})] == [
            "fallback"
        ]


@pytest.mark.asyncio
async def test_download_video_correctly(
    youtube_downloader: YoutubeDownloader,
    mock_yt_dlp: MagicMock,
    output_path: Path,
    video_id: str,
) -> None:
    yt_dlp_instance = mock_yt_dlp.return_value
    yt_dlp_instance.__enter__.return_value = yt_dlp_instance

    result = await youtube_downloader.download_video(
        video_id=video_id,
        output_path=output_path,
    )
    assert result is None

    mock_yt_dlp.assert_called_once()
    args, _ = mock_yt_dlp.call_args
    opts = args[0]
    assert opts["format"] == "bestvideo[ext=webm][height<=1080]"
    assert opts["postprocessors"] == [
        {"key": "FFmpegVideoConvertor", "preferedformat": "mp4"}
    ]
    flags = opts["postprocessor_args"]["videoconvertor+ffmpeg_o"]
    assert flags[flags.index("-crf") + 1] == "28"
    assert flags[flags.index("-preset") + 1] == "medium"
    assert flags[flags.index("-c:v") + 1] == "libx265"
    assert flags[flags.index("-movflags") + 1] == "+faststart"
    assert "-an" in flags
    assert list(output_path.parent.iterdir()) == [output_path.with_suffix(".mp4")]

    yt_dlp_instance.extract_info.assert_called_once_with(
        f"https://www.youtube.com/watch?v={video_id}", download=False, process=False
    )
    yt_dlp_instance.process_ie_result.assert_called_once_with(
        {"id": video_id}, download=True
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("on_progress", [None, MagicMock()], ids=["silent", "progress"])
async def test_video_encoder_gets_cpu_count_outside_saved_media_key(
    youtube_downloader: YoutubeDownloader,
    mock_yt_dlp: MagicMock,
    output_path: Path,
    video_id: str,
    on_progress: MagicMock | None,
) -> None:
    instance = mock_yt_dlp.return_value
    instance.__enter__.return_value = instance

    with patch("os.process_cpu_count", return_value=6):
        await youtube_downloader.download_video(
            video_id, output_path, on_progress=on_progress
        )

    opts = mock_yt_dlp.call_args.args[0]
    flags = opts["postprocessor_args"]["videoconvertor+ffmpeg_o"]
    assert ("-x265-params", "pools=6") in pairwise(flags)
    assert ("-crf", "28") in pairwise(flags)
    assert ("-progress" in flags) == (on_progress is not None)
    # A machine-specific value in the key would re-encode every saved song.
    assert b"pools" not in youtube_downloader.media_settings(video_id)


@pytest.mark.asyncio
async def test_failed_conversion_does_not_block_next_video(
    youtube_downloader: YoutubeDownloader,
    mock_yt_dlp: MagicMock,
    output_path: Path,
    video_id: str,
) -> None:
    instance = mock_yt_dlp.return_value
    instance.__enter__.return_value = instance
    success = instance.process_ie_result.side_effect
    instance.process_ie_result.side_effect = DownloadError("Conversion failed")
    with pytest.raises(YoutubeDownloaderException, match="Conversion failed"):
        await youtube_downloader.download_video(video_id, output_path)
    assert not list(output_path.parent.iterdir())

    instance.process_ie_result.side_effect = success
    await asyncio.wait_for(
        youtube_downloader.download_video(video_id, output_path), timeout=2
    )
    assert output_path.with_suffix(".mp4").read_bytes() == b"finished"


@pytest.mark.asyncio
async def test_failed_conversion_keeps_previous_video(
    youtube_downloader: YoutubeDownloader,
    mock_yt_dlp: MagicMock,
    output_path: Path,
    video_id: str,
) -> None:
    previous = output_path.with_suffix(".mp4")
    previous.write_bytes(b"previous")
    instance = mock_yt_dlp.return_value
    instance.__enter__.return_value = instance
    instance.process_ie_result.side_effect = None
    instance.process_ie_result.return_value = None

    with pytest.raises(
        YoutubeDownloaderException, match="Media conversion failed"
    ) as failure:
        await youtube_downloader.download_video(video_id, output_path)

    assert failure.value.reason == "Video conversion failed"
    assert previous.read_bytes() == b"previous"
    assert list(output_path.parent.iterdir()) == [previous]


@pytest.mark.asyncio
async def test_download_audio_correctly(
    youtube_downloader: YoutubeDownloader,
    mock_yt_dlp: MagicMock,
    output_path: Path,
    video_id: str,
) -> None:
    yt_dlp_instance = mock_yt_dlp.return_value
    yt_dlp_instance.__enter__.return_value = yt_dlp_instance

    result = await youtube_downloader.download_audio(
        video_id=video_id,
        output_path=output_path,
    )

    mock_yt_dlp.assert_called_once()
    args, _ = mock_yt_dlp.call_args
    opts = args[0]
    assert result == Path(f"{output_path}.m4a")
    assert opts["postprocessors"] == [
        {
            "key": "FFmpegExtractAudio",
            "preferredcodec": "m4a>best/mp3",
            "preferredquality": "192",
        }
    ]
    assert output_path.with_suffix(".m4a").read_bytes() == b"finished"

    yt_dlp_instance.extract_info.assert_called_once_with(
        f"https://www.youtube.com/watch?v={video_id}", download=False, process=False
    )
    yt_dlp_instance.process_ie_result.assert_called_once_with(
        {"id": video_id}, download=True
    )


@pytest.mark.asyncio
async def test_progress_reports_download_processing_and_published_file(
    youtube_downloader: YoutubeDownloader,
    mock_yt_dlp: MagicMock,
    output_path: Path,
    video_id: str,
) -> None:
    instance = mock_yt_dlp.return_value
    instance.__enter__.return_value = instance
    finish = instance.process_ie_result.side_effect
    events: list[tuple[str, str, float | None, float | None, float | None]] = []

    def report(
        kind: str,
        stage: str,
        percent: float | None,
        speed: float | None,
        eta: float | None,
    ) -> None:
        if stage == "finished":
            assert output_path.with_suffix(".m4a").exists()
        events.append((kind, stage, percent, speed, eta))

    def process(info: dict[str, str], *, download: bool) -> dict[str, str]:
        opts = mock_yt_dlp.call_args.args[0]
        hook = opts["progress_hooks"][0]
        hook(
            {
                "status": "downloading",
                "downloaded_bytes": 25,
                "total_bytes_estimate": 100,
                "speed": 10,
                "eta": 8,
            }
        )
        hook(
            {
                "status": "downloading",
                "downloaded_bytes": float("nan"),
                "total_bytes": 0,
                "speed": -1,
                "eta": "unknown",
            }
        )
        hook({"status": "finished"})
        opts["postprocessor_hooks"][0]({"status": "started"})
        return finish(info, download=download)

    instance.process_ie_result.side_effect = process
    await youtube_downloader.download_audio(video_id, output_path, on_progress=report)
    assert events == [
        ("audio", "downloading", 25.0, 10.0, 8.0),
        ("audio", "downloading", None, None, None),
        ("audio", "processing", None, None, None),
        ("audio", "processing", None, None, None),
        ("audio", "finished", 100.0, None, None),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("hooks", ["progress_hooks", "postprocessor_hooks"])
@pytest.mark.parametrize("on_progress", [None, MagicMock()], ids=["silent", "progress"])
async def test_cancel_stops_a_running_download_without_retrying(
    youtube_downloader: YoutubeDownloader,
    mock_yt_dlp: MagicMock,
    output_path: Path,
    video_id: str,
    hooks: str,
    on_progress: MagicMock | None,
) -> None:
    instance = mock_yt_dlp.return_value
    instance.__enter__.return_value = instance

    def process(info: dict[str, str], *, download: bool) -> None:
        youtube_downloader.cancel()
        for hook in mock_yt_dlp.call_args.args[0][hooks]:
            hook({"status": "started"})
        raise AssertionError("The download continued")

    instance.process_ie_result.side_effect = process
    with pytest.raises(YoutubeDownloaderException) as failure:
        await youtube_downloader.download_audio(
            video_id, output_path, on_progress=on_progress
        )
    assert isinstance(failure.value.__cause__, DownloadCancelled)
    instance.process_ie_result.assert_called_once()
    assert not list(output_path.parent.iterdir())
    if on_progress:
        assert "failed" not in [entry.args[1] for entry in on_progress.call_args_list]


@pytest.mark.asyncio
async def test_cancel_prevents_the_next_download_from_starting(
    youtube_downloader: YoutubeDownloader,
    mock_yt_dlp: MagicMock,
    output_path: Path,
    video_id: str,
) -> None:
    youtube_downloader.cancel()
    with pytest.raises(YoutubeDownloaderException):
        await youtube_downloader.download_video(video_id, output_path)
    mock_yt_dlp.assert_not_called()


def test_encoding_reports_live_progress_before_ffmpeg_finishes(tmp_path: Path) -> None:
    received = Event()

    def signal(*_: object) -> None:
        received.set()

    report = MagicMock(side_effect=signal)
    progress = EncodingProgress(tmp_path / "progress.log", report)
    progress.path.write_text(
        "out_time_us=5000000\nspeed=0.25x\nprogress=continue\n"
        "out_time_us=30000000\nspeed= 0.5x\nprogress=continue\n"
        "out_time_us=35000000\n"
    )
    progress.start(120)
    try:
        assert received.wait(timeout=5)
        report.assert_called_with("video", "encoding", 25, 0.5, 180)
    finally:
        progress.stop()


def test_encoding_handles_unknown_duration_and_speed(tmp_path: Path) -> None:
    report = MagicMock()
    progress = EncodingProgress(tmp_path / "progress.log", report)
    progress.path.write_text("out_time_us=9000000\nspeed=N/A\nprogress=continue\n")
    progress.start(None)
    progress.stop()
    report.assert_not_called()
    progress.start(8)
    progress.stop()
    report.assert_called_with("video", "encoding", 99, None, None)


@pytest.mark.asyncio
async def test_progress_reports_failure_without_finishing(
    youtube_downloader: YoutubeDownloader,
    mock_yt_dlp: MagicMock,
    output_path: Path,
    video_id: str,
) -> None:
    instance = mock_yt_dlp.return_value
    instance.__enter__.return_value = instance
    instance.process_ie_result.side_effect = DownloadError("Conversion failed")
    report = MagicMock()
    with pytest.raises(YoutubeDownloaderException):
        await youtube_downloader.download_video(
            video_id, output_path, on_progress=report
        )
    report.assert_called_once_with("video", "failed", None, None, None)


@pytest.mark.asyncio
async def test_download_audio_publishes_mp3_fallback(
    youtube_downloader: YoutubeDownloader,
    mock_yt_dlp: MagicMock,
    output_path: Path,
    video_id: str,
) -> None:
    instance = mock_yt_dlp.return_value
    instance.__enter__.return_value = instance

    def finish_fallback(info: dict[str, str], *, download: bool) -> dict[str, str]:
        assert download and info["id"] == video_id
        template = mock_yt_dlp.call_args.args[0]["outtmpl"]
        Path(template % {"ext": "mp3"}).write_bytes(b"converted")
        return info

    instance.process_ie_result.side_effect = finish_fallback
    result = await youtube_downloader.download_audio(video_id, output_path)

    assert result == Path(f"{output_path}.mp3")
    assert output_path.with_suffix(".mp3").read_bytes() == b"converted"
    assert not output_path.with_suffix(".m4a").exists()
    mock_yt_dlp.assert_called_once()
    instance.process_ie_result.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("filename", "expected_template_name"),
    [
        ("Artist - %(id)s", "Artist - %%(id)s"),
        ("100% Song", "100%% Song"),
    ],
)
async def test_download_video_escapes_percent_in_filename(
    youtube_downloader: YoutubeDownloader,
    mock_yt_dlp: MagicMock,
    tmp_path: Path,
    video_id: str,
    filename: str,
    expected_template_name: str,
) -> None:
    output_path = tmp_path / filename
    yt_dlp_instance = mock_yt_dlp.return_value
    yt_dlp_instance.__enter__.return_value = yt_dlp_instance

    await youtube_downloader.download_video(
        video_id=video_id,
        output_path=output_path,
    )

    opts = mock_yt_dlp.call_args.args[0]
    assert Path(opts["outtmpl"]).name == f"{expected_template_name}.%(ext)s"
    assert Path(f"{output_path}.mp4").read_bytes() == b"finished"


@pytest.mark.asyncio
async def test_download_video_with_complex_name(
    youtube_downloader: YoutubeDownloader,
    mock_yt_dlp: MagicMock,
    tmp_path: Path,
    video_id: str,
) -> None:
    output_path = tmp_path / "Test feat. You - My Song" / "Test feat. You - My Song"
    yt_dlp_instance = mock_yt_dlp.return_value
    yt_dlp_instance.__enter__.return_value = yt_dlp_instance

    await youtube_downloader.download_video(
        video_id=video_id,
        output_path=output_path,
    )

    mock_yt_dlp.assert_called_once()
    args, _ = mock_yt_dlp.call_args
    opts = args[0]

    assert Path(opts["outtmpl"]).name == f"{output_path.name}.%(ext)s"
    assert Path(f"{output_path}.mp4").read_bytes() == b"finished"
    assert "feat" in str(opts["outtmpl"])


@pytest.mark.asyncio
async def test_shared_extraction_uses_independent_format_selection(
    youtube_downloader: YoutubeDownloader, video_id: str, output_path: Path
) -> None:
    raw = {
        "id": video_id,
        "title": "Test",
        "formats": [
            {
                "url": "https://example.invalid/audio.m4a",
                "ext": "m4a",
                "vcodec": "none",
                "acodec": "mp4a.40.2",
                "format_id": "audio",
            },
            *[
                {
                    "url": f"https://example.invalid/{h}.webm",
                    "ext": "webm",
                    "vcodec": "vp9",
                    "acodec": "none",
                    "height": h,
                    "format_id": str(h),
                }
                for h in (720, 1080, 2160)
            ],
        ],
    }

    def write_selected(ydl: YoutubeDL, info: Any) -> None:
        path = Path(ydl.prepare_filename(info))
        if path.suffix == ".webm":
            path = path.with_suffix(".mp4")
        path.write_text(info["format_id"], encoding="ascii")

    with (
        patch.object(YoutubeDL, "extract_info", return_value=raw) as extract,
        patch.object(
            YoutubeDL, "process_info", autospec=True, side_effect=write_selected
        ),
    ):
        audio, video = await youtube_downloader.extract_pair(video_id)
        assert audio is not None and video is not None
        assert audio.get("formats") is not video.get("formats")
        await asyncio.gather(
            youtube_downloader.download_audio(video_id, output_path, info=audio),
            youtube_downloader.download_video(video_id, output_path, info=video),
        )
        extract.assert_called_once_with(
            f"https://www.youtube.com/watch?v={video_id}", download=False, process=False
        )
    assert Path(f"{output_path}.m4a").read_text(encoding="ascii") == "audio"
    assert Path(f"{output_path}.mp4").read_text(encoding="ascii") == "1080"


@pytest.mark.asyncio
async def test_lazy_metadata_is_used_once_without_sharing_generators(
    youtube_downloader: YoutubeDownloader, video_id: str
) -> None:
    raw = {"id": video_id, "formats": [{"fragments": (i for i in range(2))}]}
    with patch.object(YoutubeDL, "extract_info", return_value=raw):
        audio, video = await youtube_downloader.extract_pair(video_id)
        assert audio is raw
        assert video is None


@pytest.mark.asyncio
async def test_mismatched_metadata_is_rejected(
    youtube_downloader: YoutubeDownloader, video_id: str
) -> None:
    with (
        patch.object(YoutubeDL, "extract_info", return_value={"id": "wrong"}),
        pytest.raises(YoutubeDownloaderException),
    ):
        await youtube_downloader.extract_pair(video_id)


@pytest.mark.asyncio
async def test_403_refreshes_only_failed_stream_in_clean_staging(
    youtube_downloader: YoutubeDownloader, video_id: str, output_path: Path
) -> None:
    calls: list[tuple[str, Path]] = []

    def process(ydl: YoutubeDL, info: Any, download: bool) -> Any:
        assert download and info["id"] == video_id
        opts: Any = ydl.params
        path = Path(opts["outtmpl"]["default"] % {"ext": opts["final_ext"]})
        if info.get("title") == "refreshed":
            assert opts["format"] == YoutubeDownloader._DEFAULT_VIDEO_OPTS["format"]
            assert path.suffix == ".mp4"
            assert not path.exists()
            calls.append(("refresh", path.parent))
            path.write_bytes(b"complete")
            return info
        calls.append((opts["final_ext"], path.parent))
        if path.suffix == ".mp4":
            path.write_bytes(b"partial")
            try:
                raise HTTPError(MagicMock(status=403, reason="Forbidden"))
            except HTTPError as cause:
                ydl.report_error(f"Transfer refused: {cause}")
        path.write_bytes(b"audio")
        return info

    with (
        patch.object(
            YoutubeDL,
            "extract_info",
            side_effect=[{"id": video_id}, {"id": video_id, "title": "refreshed"}],
        ) as extract,
        patch.object(
            YoutubeDL, "process_ie_result", autospec=True, side_effect=process
        ),
        patch("usdb_downloader.youtube_downloader.asyncio.sleep") as sleep,
    ):
        report = MagicMock()
        audio = await youtube_downloader.download_pair(
            video_id, output_path, on_progress=report
        )
        report.assert_any_call("video", "retrying", None, None, None)
        assert extract.call_count == 2
        for request in extract.call_args_list:
            assert request.args == (f"https://www.youtube.com/watch?v={video_id}",)
            assert request.kwargs == {"download": False, "process": False}
        sleep.assert_awaited_once()
    assert sorted(kind for kind, _ in calls) == ["m4a", "mp4", "refresh"]
    assert len({directory for _, directory in calls}) == 3
    assert all(not directory.exists() for _, directory in calls)
    assert audio.read_bytes() == b"audio"
    assert Path(f"{output_path}.mp4").read_bytes() == b"complete"


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "attempts"), [(403, 2), (404, 1), (429, 1)])
async def test_media_retries_are_bounded(
    youtube_downloader: YoutubeDownloader,
    video_id: str,
    output_path: Path,
    status: int,
    attempts: int,
) -> None:
    def extract(_url: str) -> dict[str, Any]:
        return {
            "id": video_id,
            "title": "test",
            "formats": [
                {
                    "url": "https://example.invalid/audio.m4a",
                    "ext": "m4a",
                    "vcodec": "none",
                    "acodec": "mp4a.40.2",
                }
            ],
        }

    # Let the installed yt-dlp wrap a real HTTPError in DownloadError.
    with (
        patch.object(YoutubeIE, "_real_extract", side_effect=extract) as extraction,
        patch.object(
            YoutubeDL,
            "urlopen",
            side_effect=HTTPError(MagicMock(status=status, reason="test")),
        ) as transfer,
        patch("usdb_downloader.youtube_downloader.asyncio.sleep"),
        pytest.raises(YoutubeDownloaderException) as failure,
    ):
        await youtube_downloader.download_audio(video_id, output_path)
    assert failure.value.reason == f"Audio download failed (HTTP {status})"
    assert extraction.call_count == transfer.call_count == attempts
    assert not list(output_path.parent.iterdir())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("message", "detail"),
    [
        ("This video is unavailable", "This video is unavailable"),
        (_COPYRIGHT_CLAIM, _COPYRIGHT_CLAIM),
        (f"Please sign in. {_LOGIN_HINT}", "Please sign in"),
        (
            "Private video. Sign in if you've been granted access to this video. "
            + _LOGIN_HINT,
            "private video",
        ),
        (
            f"Sign in to confirm you\u2019re not a bot. {_LOGIN_HINT}",
            "YouTube is blocking requests; try again later",
        ),
        (
            "This content isn't available, try again later. The current session has "
            "been rate-limited by YouTube for up to an hour. It is recommended to "
            "use `-t sleep` to add a delay between video requests",
            "too many requests; try again in an hour",
        ),
        (
            f"Sign in to confirm your age. It may be inappropriate. {_LOGIN_HINT}",
            "age-restricted video",
        ),
    ],
    ids=[
        "missing",
        "copyright",
        "sign-in",
        "private",
        "bot-check",
        "rate-limit",
        "age-limit",
    ],
)
async def test_lookup_failure_explains_what_youtube_reported(
    youtube_downloader: YoutubeDownloader,
    video_id: str,
    caplog: pytest.LogCaptureFixture,
    message: str,
    detail: str,
) -> None:
    # Let the installed yt-dlp wrap the error the way it does for real videos.
    with (
        patch.object(
            YoutubeIE,
            "_real_extract",
            side_effect=ExtractorError(message, expected=True),
        ),
        caplog.at_level("ERROR"),
        pytest.raises(YoutubeDownloaderException) as failure,
    ):
        await youtube_downloader.extract_pair(video_id)
    assert failure.value.reason == f"YouTube lookup failed ({detail})"
    # Verbose mode prints only the log.
    assert failure.value.reason in caplog.text


@pytest.mark.asyncio
async def test_long_youtube_message_is_shortened(
    youtube_downloader: YoutubeDownloader, video_id: str
) -> None:
    message = "Blocked [red]here[/red] " + "x " * 500
    with (
        patch.object(YoutubeIE, "_real_extract", side_effect=ExtractorError(message)),
        pytest.raises(YoutubeDownloaderException) as failure,
    ):
        await youtube_downloader.extract_pair(video_id)
    reason = failure.value.reason
    assert reason.startswith("YouTube lookup failed (Blocked [red]here[/red] x x")
    assert reason.endswith("x…)")
    assert len(reason) <= 250


@pytest.mark.asyncio
async def test_youtube_answer_wins_over_the_error_before_it(
    youtube_downloader: YoutubeDownloader, video_id: str
) -> None:
    answer = ExtractorError("This video does not exist", expected=True)
    answer.__context__ = HTTPError(MagicMock(status=404, reason="Not Found"))
    with (
        patch.object(YoutubeIE, "_real_extract", side_effect=answer),
        pytest.raises(YoutubeDownloaderException) as failure,
    ):
        await youtube_downloader.extract_pair(video_id)
    assert failure.value.reason == "YouTube lookup failed (This video does not exist)"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("problem", "origin", "detail"),
    [
        (HTTPError(MagicMock(status=429, reason="Too Many")), None, "HTTP 429"),
        (TransportError("Read timed out."), TimeoutError(), "timed out"),
        (TransportError("name resolution"), OSError(), "connection problem"),
        (
            TransportError("not permitted"),
            PermissionError(errno.EPERM, os.strerror(errno.EPERM)),
            "connection problem",
        ),
    ],
    ids=["http", "timeout", "offline", "firewall"],
)
async def test_lookup_failure_explains_network_problems(
    youtube_downloader: YoutubeDownloader,
    video_id: str,
    problem: RequestError,
    origin: Exception | None,
    detail: str,
) -> None:
    def extract(_url: str) -> None:
        try:
            raise problem from origin
        except RequestError as cause:
            raise ExtractorError("Unable to download page", cause=cause) from cause

    with (
        patch.object(YoutubeIE, "_real_extract", side_effect=extract),
        pytest.raises(YoutubeDownloaderException) as failure,
    ):
        await youtube_downloader.extract_pair(video_id)
    assert failure.value.reason == f"YouTube lookup failed ({detail})"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reply", "detail"),
    [
        (Response(BytesIO(), _AUDIO_STREAM["url"], {}), "Did not get any data blocks"),
        (TransportError("Read timed out."), "timed out"),
        (TransportError("refused, url: /private?ip=1"), "connection problem"),
        (HTTPError(MagicMock(status=503, reason="Unavailable")), "HTTP 503"),
    ],
    ids=["empty", "timeout", "dropped", "server-error"],
)
async def test_broken_transfer_is_explained(
    youtube_downloader: YoutubeDownloader,
    video_id: str,
    output_path: Path,
    reply: Response | RequestError,
    detail: str,
) -> None:
    info = {"id": video_id, "title": "test", "formats": [_AUDIO_STREAM]}
    # yt-dlp's own downloader reports these as text, without the original error.
    with (
        patch.object(YoutubeIE, "_real_extract", return_value=info),
        patch.object(YoutubeDL, "urlopen", side_effect=[reply] * 3) as transfer,
        patch("yt_dlp.utils._utils.time.sleep"),
        pytest.raises(YoutubeDownloaderException) as failure,
    ):
        await youtube_downloader.download_audio(video_id, output_path)
    assert failure.value.reason == f"Audio download failed ({detail})"
    assert transfer.call_count == (1 if isinstance(reply, Response) else 3)


def test_temporary_lookup_failure_retries_twice() -> None:
    error = ExtractorError("lookup failed", cause=TransportError("timeout"))
    options: Any = dict(YoutubeDownloader._DEFAULT_COMMON_OPTS)
    with (
        YoutubeDL(options) as ydl,
        patch.object(YoutubeIE, "_download_webpage", side_effect=error) as fetch,
        patch("yt_dlp.utils._utils.time.sleep"),
    ):
        extractor: Any = YoutubeIE(ydl)
        extractor._download_webpage_with_retries("https://example.invalid", "id")
    assert fetch.call_count == 3


@pytest.mark.asyncio
async def test_exhausted_fragment_retries_never_publish_incomplete_audio(
    youtube_downloader: YoutubeDownloader, video_id: str, output_path: Path
) -> None:
    urls = ["https://example.invalid/first", "https://example.invalid/second"]
    stream = {
        **_AUDIO_STREAM,
        "protocol": "http_dash_segments",
        "fragments": [{"url": url} for url in urls],
    }
    info = {"id": video_id, "title": "test", "formats": [stream]}

    def fetch(request: Any) -> Response:
        if request.url == urls[0]:
            return Response(BytesIO(b"first"), urls[0], {})
        raise HTTPError(MagicMock(status=503, reason="Unavailable"))

    with (
        patch.object(YoutubeIE, "_real_extract", return_value=info),
        patch.object(YoutubeDL, "urlopen", side_effect=fetch) as transfer,
        patch("yt_dlp.utils._utils.time.sleep"),
        pytest.raises(YoutubeDownloaderException),
    ):
        await youtube_downloader.download_audio(video_id, output_path)
    requests = [call.args[0].url for call in transfer.call_args_list]
    assert requests.count(urls[0]) == 1
    assert requests.count(urls[1]) == 3
    assert not list(output_path.parent.iterdir())


@pytest.mark.asyncio
async def test_temporary_server_failure_recovers_without_new_lookup(
    youtube_downloader: YoutubeDownloader, video_id: str, output_path: Path
) -> None:
    info = {"id": video_id, "title": "test", "formats": [_AUDIO_STREAM]}
    replies = [
        HTTPError(MagicMock(status=503, reason="Unavailable")),
        Response(BytesIO(b"audio"), _AUDIO_STREAM["url"], {}),
    ]
    with (
        patch.object(YoutubeIE, "_real_extract", return_value=info) as lookup,
        patch.object(YoutubeDL, "urlopen", side_effect=replies) as transfer,
        patch("yt_dlp.utils._utils.time.sleep") as sleep,
    ):
        audio = await youtube_downloader.download_audio(video_id, output_path)
    assert audio.read_bytes() == b"audio"
    assert transfer.call_count == 2
    lookup.assert_called_once()
    sleep.assert_called_once_with(1)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "code", [errno.ENOSPC, errno.EACCES], ids=["disk-full", "no-permission"]
)
async def test_disk_problem_is_explained(
    youtube_downloader: YoutubeDownloader, video_id: str, output_path: Path, code: int
) -> None:
    info = {"id": video_id, "title": "test", "formats": [_AUDIO_STREAM]}
    with (
        patch.object(YoutubeIE, "_real_extract", return_value=info),
        patch.object(YoutubeDL, "dl", side_effect=OSError(code, os.strerror(code))),
        pytest.raises(YoutubeDownloaderException) as failure,
    ):
        await youtube_downloader.download_audio(video_id, output_path)
    assert failure.value.reason == f"Audio download failed ({os.strerror(code)})"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "stream"),
    [("audio", "separate audio track"), ("video", "WebM video up to 1080p")],
    ids=["audio", "video"],
)
async def test_missing_stream_is_named(
    youtube_downloader: YoutubeDownloader,
    video_id: str,
    output_path: Path,
    caplog: pytest.LogCaptureFixture,
    kind: str,
    stream: str,
) -> None:
    combined = {
        "url": "https://example.invalid/combined.mp4",
        "ext": "mp4",
        "height": 360,
        "vcodec": "avc1.42001E",
        "acodec": "mp4a.40.2",
    }
    info = {"id": video_id, "title": "test", "formats": [combined]}
    with (
        patch.object(YoutubeIE, "_real_extract", return_value=info),
        caplog.at_level("ERROR"),
        pytest.raises(YoutubeDownloaderException) as failure,
    ):
        await getattr(youtube_downloader, f"download_{kind}")(video_id, output_path)
    assert failure.value.reason == (
        f"{kind.title()} download failed (YouTube offered no {stream}; try again later)"
    )
    assert failure.value.reason in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("last_line", "reason"),
    [
        (
            "ffmpeg not found. Please install or provide the path using "
            "--ffmpeg-location",
            "Video conversion failed (FFmpeg is not installed)",
        ),
        (
            "Error opening output files: Encoder not found",
            "Video conversion failed (Error opening output files: Encoder not found)",
        ),
        ("Conversion failed!", "Video conversion failed"),
        ("frame=   12 fps=3.1 q=26.4 size=     256KiB", "Video conversion failed"),
    ],
    ids=["not-installed", "explained", "unexplained", "killed"],
)
async def test_failed_conversion_shows_ffmpeg_explanation(
    youtube_downloader: YoutubeDownloader,
    video_id: str,
    output_path: Path,
    last_line: str,
    reason: str,
) -> None:
    def transfer(name: str, *_: object, **__: object) -> tuple[bool, bool]:
        Path(name).write_bytes(b"video")
        return True, True

    info = {"id": video_id, "title": "test", "formats": [_VIDEO_STREAM]}
    with (
        patch.object(YoutubeIE, "_real_extract", return_value=info),
        patch.object(YoutubeDL, "dl", side_effect=transfer),
        patch.object(
            FFmpegPostProcessor,
            "real_run_ffmpeg",
            side_effect=FFmpegPostProcessorError(last_line),
        ),
        pytest.raises(YoutubeDownloaderException) as failure,
    ):
        await youtube_downloader.download_video(video_id, output_path)
    assert failure.value.reason == reason


@pytest.mark.asyncio
async def test_extraction_denial_does_not_retry_or_start_transfers(
    youtube_downloader: YoutubeDownloader, video_id: str, output_path: Path
) -> None:
    with (
        patch.object(
            YoutubeDL,
            "extract_info",
            side_effect=DownloadError("HTTP Error 403: Forbidden"),
        ) as extract,
        patch.object(YoutubeDL, "dl") as transfer,
        pytest.raises(YoutubeDownloaderException, match="Media extraction failed"),
    ):
        await youtube_downloader.download_pair(video_id, output_path)
    extract.assert_called_once()
    transfer.assert_not_called()
    assert not list(output_path.parent.iterdir())


@pytest.mark.asyncio
@pytest.mark.parametrize("unexpected_stream", ["audio", "video"])
async def test_pair_propagates_unexpected_failure_when_both_streams_fail(
    youtube_downloader: YoutubeDownloader,
    video_id: str,
    output_path: Path,
    unexpected_stream: str,
) -> None:
    unexpected = RuntimeError("internal failure")
    expected = YoutubeDownloaderException("transfer failed")
    youtube_downloader.extract_pair = AsyncMock(return_value=({}, {}))
    youtube_downloader.download_audio = AsyncMock(
        side_effect=unexpected if unexpected_stream == "audio" else expected
    )
    youtube_downloader.download_video = AsyncMock(
        side_effect=unexpected if unexpected_stream == "video" else expected
    )
    with pytest.raises(RuntimeError, match="internal failure"):
        await youtube_downloader.download_pair(video_id, output_path)
    youtube_downloader.download_audio.assert_awaited_once()
    youtube_downloader.download_video.assert_awaited_once()


@pytest.mark.asyncio
async def test_wrapped_extractor_403_is_not_a_media_retry(
    youtube_downloader: YoutubeDownloader, video_id: str, output_path: Path
) -> None:
    def denied(_url: str) -> None:
        try:
            raise HTTPError(MagicMock(status=403, reason="Forbidden"))
        except HTTPError as cause:
            raise ExtractorError(
                "unable to download video data", cause=cause
            ) from cause

    with (
        patch.object(YoutubeIE, "_real_extract", side_effect=denied) as extract,
        patch.object(YoutubeDL, "dl") as transfer,
        patch("usdb_downloader.youtube_downloader.asyncio.sleep") as sleep,
        pytest.raises(YoutubeDownloaderException),
    ):
        await youtube_downloader.download_video(video_id, output_path)
    extract.assert_called_once()
    transfer.assert_not_called()
    sleep.assert_not_awaited()


@pytest.mark.asyncio
async def test_pair_reports_both_safe_failure_reasons(
    youtube_downloader: YoutubeDownloader, video_id: str, output_path: Path
) -> None:
    youtube_downloader.extract_pair = AsyncMock(return_value=({}, {}))
    youtube_downloader.download_audio = AsyncMock(
        side_effect=YoutubeDownloaderException(
            "private URL", reason="Audio download failed"
        )
    )
    youtube_downloader.download_video = AsyncMock(
        side_effect=YoutubeDownloaderException(
            "private URL", reason="Video conversion failed"
        )
    )
    with pytest.raises(YoutubeDownloaderException) as failure:
        await youtube_downloader.download_pair(video_id, output_path)
    assert failure.value.reason == "Audio download failed · Video conversion failed"


@pytest.mark.asyncio
async def test_pair_keeps_both_unexpected_errors(
    youtube_downloader: YoutubeDownloader, video_id: str, output_path: Path
) -> None:
    youtube_downloader.extract_pair = AsyncMock(return_value=({}, {}))
    audio_error = ValueError("audio")
    video_error = RuntimeError("video")
    youtube_downloader.download_audio = AsyncMock(side_effect=audio_error)
    youtube_downloader.download_video = AsyncMock(side_effect=video_error)

    with pytest.raises(ExceptionGroup) as errors:
        await youtube_downloader.download_pair(video_id, output_path)
    assert errors.value.exceptions == (audio_error, video_error)


@pytest.mark.asyncio
@pytest.mark.parametrize("retry", [False, True])
async def test_fresh_extraction_rejects_mismatched_video_before_transfer(
    youtube_downloader: YoutubeDownloader, video_id: str, output_path: Path, retry: bool
) -> None:
    def metadata(identifier: str) -> dict[str, Any]:
        return {
            "id": identifier,
            "title": "test",
            "formats": [
                {
                    "url": "https://example.invalid/video.webm",
                    "ext": "webm",
                    "vcodec": "vp9",
                    "acodec": "none",
                    "height": 1080,
                }
            ],
        }

    with (
        patch.object(
            YoutubeIE, "_real_extract", return_value=metadata("fWNaR-rxAic")
        ) as extract,
        patch.object(
            YoutubeDL,
            "dl",
            side_effect=HTTPError(MagicMock(status=403, reason="Forbidden")),
        ) as transfer,
        patch("usdb_downloader.youtube_downloader.asyncio.sleep") as sleep,
        pytest.raises(YoutubeDownloaderException) as failure,
    ):
        info: Any = metadata(video_id) if retry else None
        await youtube_downloader.download_video(video_id, output_path, info=info)
    detail = "YouTube returned a different video"
    assert failure.value.reason == f"Video download failed ({detail})"
    extract.assert_called_once()
    assert transfer.call_count == sleep.await_count == int(retry)
    assert not list(output_path.parent.iterdir())
