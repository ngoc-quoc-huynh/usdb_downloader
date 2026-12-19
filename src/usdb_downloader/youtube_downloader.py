from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any, Final, cast

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

from usdb_downloader.silent_logger import SilentLogger

if TYPE_CHECKING:
    from collections.abc import Mapping

logger = logging.getLogger(__name__)


class YoutubeDownloaderException(Exception):
    """Custom exception for YoutubeDownloader errors."""


class YoutubeDownloader:
    _DEFAULT_COMMON_OPTS: Final[Mapping[str, Any]] = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "no_color": True,
        "concurrent_fragment_downloads": 5,
        "logger": SilentLogger(),
    }
    _DEFAULT_VIDEO_OPTS: Final[Mapping[str, Any]] = {
        **_DEFAULT_COMMON_OPTS,
        "format": "bestvideo[ext=webm][height<=1080]",
        "final_ext": "mp4",
        "postprocessors": [
            {"key": "FFmpegVideoConvertor", "preferedformat": "mp4"},
        ],
        "postprocessor_args": {
            # Keep source presentation times without forcing a frame rate.
            "videoconvertor+ffmpeg_o": [
                "-an",
                "-c:v",
                "libx265",
                "-crf",
                "28",
                "-preset",
                "medium",
                "-pix_fmt",
                "yuv420p",
                "-tag:v",
                "hvc1",
                "-fps_mode",
                "passthrough",
                "-enc_time_base",
                "1:90000",
                "-movflags",
                "+faststart",
            ],
        },
    }
    _DEFAULT_AUDIO_OPTS: Final[Mapping[str, Any]] = {
        **_DEFAULT_COMMON_OPTS,
        "format": (
            # Match AAC-LC and HE-AAC v1/v2 without preferring a lower bitrate.
            r'bestaudio[ext=m4a][acodec~="^(aac|mp4a\.40\.(2|5|29))$"]'
            "/bestaudio[ext!=m4a]"
        ),
        "final_ext": "m4a",
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "m4a>best/mp3",
                "preferredquality": "192",
            }
        ],
    }

    @classmethod
    def media_settings(cls, video_id: str) -> bytes:
        # Exclude logging and transport options that do not affect the output.
        keys = ("format", "final_ext", "postprocessors", "postprocessor_args")
        options = [
            {key: opts.get(key) for key in keys}
            for opts in (cls._DEFAULT_AUDIO_OPTS, cls._DEFAULT_VIDEO_OPTS)
        ]
        return json.dumps([video_id, options], sort_keys=True).encode()

    async def download_video(self, video_id: str, output_path: Path) -> None:
        try:
            logger.info("Starting download video with id %s", video_id)
            await asyncio.to_thread(
                self._download,
                video_id,
                output_path,
                self._DEFAULT_VIDEO_OPTS,
            )
            logger.info("Successfully downloaded video with id %s", video_id)
        except (DownloadError, OSError) as e:
            error_msg = str(e)
            logger.error("Failed to download video with id %s: %s", video_id, error_msg)
            raise YoutubeDownloaderException(
                f"Failed to download video: {error_msg}"
            ) from e

    async def download_audio(self, video_id: str, output_path: Path) -> Path:
        try:
            logger.info("Starting download audio with id %s", video_id)
            result = await asyncio.to_thread(
                self._download,
                video_id,
                output_path,
                self._DEFAULT_AUDIO_OPTS,
            )
            logger.info("Successfully downloaded audio with id %s", video_id)
            return result
        except (DownloadError, OSError) as e:
            error_msg = str(e)
            logger.error("Failed to download audio with id %s: %s", video_id, error_msg)
            raise YoutubeDownloaderException(
                f"Failed to download audio: {error_msg}"
            ) from e

    @classmethod
    def _build_download_url(cls, video_id: str) -> str:
        return f"https://www.youtube.com/watch?v={video_id}"

    @classmethod
    def _download(
        cls,
        video_id: str,
        output_path: Path,
        base_opts: Mapping[str, Any],
    ) -> Path:
        url = cls._build_download_url(video_id)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        # Audio and video can both arrive as WebM. Isolate their intermediates
        # and publish only completed conversions on the same filesystem.
        with TemporaryDirectory(dir=output_path.parent) as directory:
            staged = Path(directory) / output_path.name
            template = str(staged).replace("%", "%%") + ".%(ext)s"
            opts = {**base_opts, "outtmpl": template}
            with YoutubeDL(cast("Any", opts)) as ydl:
                if ydl.download([url]):
                    raise DownloadError("Media conversion failed")
            ext = base_opts["final_ext"]
            if ext == "m4a" and not Path(f"{staged}.m4a").is_file():
                ext = "mp3"
            return Path(f"{staged}.{ext}").replace(f"{output_path}.{ext}")
