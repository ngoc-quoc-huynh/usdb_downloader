from __future__ import annotations

import asyncio
import json
import logging
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any, Final, cast

from yt_dlp import YoutubeDL
from yt_dlp.networking.exceptions import HTTPError
from yt_dlp.utils import DownloadError, YoutubeDLError

from usdb_downloader.silent_logger import SilentLogger

if TYPE_CHECKING:
    from collections.abc import Mapping

    from yt_dlp.extractor.common import _InfoDict as MediaInfo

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

    async def download_pair(self, video_id: str, output_path: Path) -> Path:
        audio_info, video_info = await self.extract_pair(video_id)
        audio, video = await asyncio.gather(
            self.download_audio(
                video_id=video_id, output_path=output_path, info=audio_info
            ),
            self.download_video(
                video_id=video_id, output_path=output_path, info=video_info
            ),
            return_exceptions=True,
        )
        # A routine transfer failure must not hide a bug in the other worker.
        if isinstance(audio, BaseException) and isinstance(video, BaseException):
            if isinstance(audio, YoutubeDownloaderException):
                raise video
            if not isinstance(video, YoutubeDownloaderException):
                raise BaseExceptionGroup("Both media workers failed", [audio, video])
        if isinstance(audio, BaseException):
            raise audio
        if isinstance(video, BaseException):
            raise video
        return audio

    async def extract_pair(self, video_id: str) -> tuple[MediaInfo, MediaInfo | None]:
        try:
            return await asyncio.to_thread(self._extract_pair, video_id)
        except (YoutubeDLError, OSError) as error:
            logger.error(
                "Media extraction failed for %s (%s)", video_id, type(error).__name__
            )
            raise YoutubeDownloaderException("Media extraction failed") from error

    @staticmethod
    def _validated_info(
        ydl: YoutubeDL, video_id: str, info: MediaInfo | None = None
    ) -> MediaInfo:
        if info is None:
            info = ydl.extract_info(
                f"https://www.youtube.com/watch?v={video_id}",
                download=False,
                process=False,
            )
        if (
            not info
            or info.get("_type", "video") != "video"
            or info.get("id") != video_id
        ):
            raise DownloadError("Expected a single matching YouTube video")
        return info

    def _extract_pair(self, video_id: str) -> tuple[MediaInfo, MediaInfo | None]:
        with YoutubeDL(cast("Any", dict(self._DEFAULT_COMMON_OPTS))) as ydl:
            info = self._validated_info(ydl, video_id)
            if info.get("is_live") or info.get("live_status") in (
                "is_live",
                "is_upcoming",
            ):
                return info, None
            # process_ie_result mutates nested formats. Lazy fragment generators
            # cannot be copied. Use the original once and re-extract for video.
            try:
                return info, deepcopy(info)
            except TypeError:
                return info, None

    async def download_video(
        self, video_id: str, output_path: Path, *, info: MediaInfo | None = None
    ) -> None:
        await self._download_stream(
            video_id, output_path, self._DEFAULT_VIDEO_OPTS, info
        )

    async def download_audio(
        self, video_id: str, output_path: Path, *, info: MediaInfo | None = None
    ) -> Path:
        return await self._download_stream(
            video_id, output_path, self._DEFAULT_AUDIO_OPTS, info
        )

    async def _download_stream(
        self,
        video_id: str,
        output_path: Path,
        opts: Mapping[str, Any],
        info: MediaInfo | None,
    ) -> Path:
        kind = "video" if opts["final_ext"] == "mp4" else "audio"
        refreshed = False
        while True:
            try:
                return await asyncio.to_thread(
                    self._download, video_id, output_path, opts, info
                )
            except (YoutubeDLError, OSError) as error:
                if refreshed or not self._media_forbidden(error):
                    logger.error(
                        "Failed to download %s for %s (%s)",
                        kind,
                        video_id,
                        type(error).__name__,
                    )
                    raise YoutubeDownloaderException(
                        f"Failed to download {kind}: {error}"
                    ) from error

            # Discard the failed URL and partial files. A fresh yt-dlp session
            # extracts just this stream with the same format and conversion options.
            logger.warning(
                "HTTP 403 on %s for %s; refreshing media URL once", kind, video_id
            )
            refreshed = True
            info = None
            await asyncio.sleep(1)

    @staticmethod
    def _media_forbidden(error: Exception) -> bool:
        # yt-dlp raises DownloadError directly from the HTTP failure on
        # transfer. An extractor denial has an intervening ExtractorError.
        cause = error.__cause__ or error.__context__
        return (
            isinstance(error, DownloadError)
            and isinstance(cause, HTTPError)
            and cause.status == 403
        )

    def _download(
        self,
        video_id: str,
        output_path: Path,
        base_opts: Mapping[str, Any],
        info: MediaInfo | None,
    ) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        # Audio and video can both arrive as WebM. Isolate their intermediates
        # and publish only completed conversions on the same filesystem.
        with TemporaryDirectory(dir=output_path.parent) as directory:
            staged = Path(directory) / output_path.name
            template = str(staged).replace("%", "%%") + ".%(ext)s"
            opts = {**base_opts, "outtmpl": template}
            with YoutubeDL(cast("Any", opts)) as ydl:
                validated = self._validated_info(ydl, video_id, info)
                if not ydl.process_ie_result(validated, download=True):
                    raise DownloadError("Media conversion failed")
            ext = base_opts["final_ext"]
            if ext == "m4a" and not Path(f"{staged}.m4a").is_file():
                ext = "mp3"
            return Path(f"{staged}.{ext}").replace(f"{output_path}.{ext}")
