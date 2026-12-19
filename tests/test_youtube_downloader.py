from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import MagicMock, patch

import pytest
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

from usdb_downloader.youtube_downloader import (
    YoutubeDownloader,
    YoutubeDownloaderException,
)

if TYPE_CHECKING:
    from collections.abc import Generator


@pytest.fixture
def youtube_downloader() -> YoutubeDownloader:
    return YoutubeDownloader()


@pytest.fixture
def mock_yt_dlp() -> Generator[MagicMock]:
    with patch("usdb_downloader.youtube_downloader.YoutubeDL") as mock:

        def finish_download(_urls: list[str]) -> int:
            opts = mock.call_args.args[0]
            template = opts["outtmpl"]
            path = Path(template % {"ext": opts["final_ext"]})
            path.write_bytes(b"finished")
            return 0

        mock.return_value.download.side_effect = finish_download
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

    yt_dlp_instance.download.assert_called_once_with(
        [f"https://www.youtube.com/watch?v={video_id}"]
    )


@pytest.mark.asyncio
async def test_download_video_raises_exception_on_download_error(
    youtube_downloader: YoutubeDownloader,
    mock_yt_dlp: MagicMock,
    output_path: Path,
    video_id: str,
) -> None:
    yt_dlp_instance = mock_yt_dlp.return_value
    yt_dlp_instance.__enter__.return_value = yt_dlp_instance
    yt_dlp_instance.download.side_effect = DownloadError("Download failed")

    with pytest.raises(YoutubeDownloaderException) as e:
        await youtube_downloader.download_video(
            video_id=video_id, output_path=output_path
        )

    assert "Failed to download video: Download failed" in str(e.value)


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
    instance.download.side_effect = None
    instance.download.return_value = 1

    with pytest.raises(YoutubeDownloaderException, match="Media conversion failed"):
        await youtube_downloader.download_video(video_id, output_path)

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

    yt_dlp_instance.download.assert_called_once_with(
        [f"https://www.youtube.com/watch?v={video_id}"]
    )


@pytest.mark.asyncio
async def test_download_audio_publishes_mp3_fallback(
    youtube_downloader: YoutubeDownloader,
    mock_yt_dlp: MagicMock,
    output_path: Path,
    video_id: str,
) -> None:
    instance = mock_yt_dlp.return_value
    instance.__enter__.return_value = instance

    def finish_fallback(_urls: list[str]) -> int:
        template = mock_yt_dlp.call_args.args[0]["outtmpl"]
        Path(template % {"ext": "mp3"}).write_bytes(b"converted")
        return 0

    instance.download.side_effect = finish_fallback
    result = await youtube_downloader.download_audio(video_id, output_path)

    assert result == Path(f"{output_path}.mp3")
    assert output_path.with_suffix(".mp3").read_bytes() == b"converted"
    assert not output_path.with_suffix(".m4a").exists()
    mock_yt_dlp.assert_called_once()
    instance.download.assert_called_once()


@pytest.mark.asyncio
async def test_download_audio_raises_exception_on_download_error(
    youtube_downloader: YoutubeDownloader,
    mock_yt_dlp: MagicMock,
    output_path: Path,
    video_id: str,
) -> None:
    yt_dlp_instance = mock_yt_dlp.return_value
    yt_dlp_instance.__enter__.return_value = yt_dlp_instance
    yt_dlp_instance.download.side_effect = DownloadError("Download failed")

    with pytest.raises(YoutubeDownloaderException) as exc_info:
        await youtube_downloader.download_audio(
            video_id=video_id, output_path=output_path
        )

    assert "Failed to download audio: Download failed" in str(exc_info.value)
    mock_yt_dlp.assert_called_once()
    yt_dlp_instance.download.assert_called_once()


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
