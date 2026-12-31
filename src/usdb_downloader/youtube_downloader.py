from __future__ import annotations

import asyncio
import json
import logging
import math
import os
from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from typing import TYPE_CHECKING, Any, Final, cast

from yt_dlp import YoutubeDL
from yt_dlp.networking.exceptions import HTTPError
from yt_dlp.utils import (
    DownloadCancelled,
    DownloadError,
    PostProcessingError,
    YoutubeDLError,
)

from usdb_downloader.encoding_progress import EncodingProgress
from usdb_downloader.failure_reason import failure_reason
from usdb_downloader.portable import RUNTIME, tool
from usdb_downloader.silent_logger import SilentLogger

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from yt_dlp.extractor.common import _InfoDict as MediaInfo

    from usdb_downloader.progress import ProgressCallback

logger = logging.getLogger(__name__)

# yt-dlp's name for the options of the HEVC conversion.
_ENCODER_ARGS: Final = "videoconvertor+ffmpeg_o"


class YoutubeDownloaderException(Exception):
    """Keep raw yt-dlp diagnostics separate from the user-facing reason."""

    def __init__(
        self, message: str = "", *, reason: str = "Media download failed"
    ) -> None:
        super().__init__(message)
        self.reason = reason


class YoutubeDownloader:
    _DEFAULT_COMMON_OPTS: Final[Mapping[str, Any]] = {
        **(
            {
                "ffmpeg_location": str(RUNTIME),
                "js_runtimes": {"deno": {"path": tool("deno")}},
            }
            if RUNTIME
            else {}
        ),
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "no_color": True,
        "concurrent_fragment_downloads": 5,
        # The HTTP downloader also fetches individual fragments. Keep one
        # retry budget there so failures never restart a completed stream.
        "retries": 2,
        "extractor_retries": 2,
        "retry_sleep_functions": {"http": 1},
        "skip_unavailable_fragments": False,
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
            _ENCODER_ARGS: [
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

    def __init__(self) -> None:
        self._cancelled = Event()

    def cancel(self) -> None:
        """Stop running downloads at their next progress report."""
        self._cancelled.set()

    def _stop_if_cancelled(self, _status: object = None) -> None:
        if self._cancelled.is_set():
            raise DownloadCancelled

    @classmethod
    def media_settings(cls, video_id: str) -> bytes:
        # Exclude logging and transport options that do not affect the output.
        keys = ("format", "final_ext", "postprocessors", "postprocessor_args")
        options = [
            {key: opts.get(key) for key in keys}
            for opts in (cls._DEFAULT_AUDIO_OPTS, cls._DEFAULT_VIDEO_OPTS)
        ]
        return json.dumps([video_id, options], sort_keys=True).encode()

    async def download_pair(
        self,
        video_id: str,
        output_path: Path,
        *,
        on_progress: ProgressCallback | None = None,
        process_audio: Callable[[Path], None] | None = None,
    ) -> Path:
        if on_progress is not None:
            for kind in ("audio", "video"):
                on_progress(kind, "preparing", None, None, None)
        try:
            audio_info, video_info = await self.extract_pair(video_id)
        except Exception:
            if on_progress is not None:
                for kind in ("audio", "video"):
                    on_progress(kind, "failed", None, None, None)
            raise

        def audio_progress(
            kind: str,
            stage: str,
            percent: float | None,
            speed: float | None,
            eta: float | None,
        ) -> None:
            if on_progress and stage != "finished":
                on_progress(kind, stage, percent, speed, eta)

        video_task = asyncio.create_task(
            self.download_video(
                video_id=video_id,
                output_path=output_path,
                info=video_info,
                on_progress=on_progress,
            )
        )

        async def audio_track() -> Path:
            path = await self.download_audio(
                video_id=video_id,
                output_path=output_path,
                info=audio_info,
                on_progress=audio_progress
                if process_audio and on_progress
                else on_progress,
            )
            if process_audio:
                # Don't start a scan for a pair we already know can't be saved.
                if video_task.done() and video_task.exception() is not None:
                    return path
                try:
                    await asyncio.to_thread(process_audio, path)
                except Exception:
                    if on_progress:
                        on_progress("audio", "failed", None, None, None)
                    raise
                if on_progress:
                    on_progress("audio", "finished", 100.0, None, None)
            return path

        audio, video = await asyncio.gather(
            audio_track(),
            video_task,
            return_exceptions=True,
        )
        # A routine transfer failure must not hide a bug in the other worker.
        if isinstance(audio, BaseException) and isinstance(video, BaseException):
            if isinstance(audio, YoutubeDownloaderException):
                if (
                    isinstance(video, YoutubeDownloaderException)
                    and audio.reason != video.reason
                ):
                    raise YoutubeDownloaderException(
                        "Both media downloads failed",
                        reason=f"{audio.reason} · {video.reason}",
                    ) from video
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
            reason = failure_reason(error)
            logger.error(
                "Media extraction failed for %s (%s): %s",
                video_id,
                type(error).__name__,
                reason,
            )
            raise YoutubeDownloaderException(
                "Media extraction failed", reason=reason
            ) from error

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
            raise DownloadError("YouTube returned a different video")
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
        self,
        video_id: str,
        output_path: Path,
        *,
        info: MediaInfo | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> None:
        await self._download_stream(
            video_id, output_path, self._DEFAULT_VIDEO_OPTS, info, on_progress
        )

    async def download_audio(
        self,
        video_id: str,
        output_path: Path,
        *,
        info: MediaInfo | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> Path:
        return await self._download_stream(
            video_id, output_path, self._DEFAULT_AUDIO_OPTS, info, on_progress
        )

    async def _download_stream(
        self,
        video_id: str,
        output_path: Path,
        opts: Mapping[str, Any],
        info: MediaInfo | None,
        on_progress: ProgressCallback | None,
    ) -> Path:
        kind = "video" if opts["final_ext"] == "mp4" else "audio"
        refreshed = False
        while True:
            try:
                return await asyncio.to_thread(
                    self._download, video_id, output_path, opts, info, on_progress
                )
            except (YoutubeDLError, OSError) as error:
                if self._cancelled.is_set():
                    raise YoutubeDownloaderException("Download cancelled") from error
                if refreshed or not self._media_forbidden(error):
                    if on_progress is not None:
                        on_progress(kind, "failed", None, None, None)
                    reason = failure_reason(error, kind)
                    logger.error(
                        "Failed to download %s for %s (%s): %s",
                        kind,
                        video_id,
                        type(error).__name__,
                        reason,
                    )
                    raise YoutubeDownloaderException(
                        f"Failed to download {kind}: {error}", reason=reason
                    ) from error
            except Exception:
                if on_progress is not None:
                    on_progress(kind, "failed", None, None, None)
                raise

            # Discard the failed URL and partial files. A fresh yt-dlp session
            # extracts just this stream with the same format and conversion options.
            logger.warning(
                "HTTP 403 on %s for %s; refreshing media URL once", kind, video_id
            )
            refreshed = True
            info = None
            if on_progress is not None:
                on_progress(kind, "retrying", None, None, None)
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
        on_progress: ProgressCallback | None,
    ) -> Path:
        self._stop_if_cancelled()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        # Audio and video can both arrive as WebM. Isolate their intermediates
        # and publish only completed conversions on the same filesystem.
        with (
            TemporaryDirectory(dir=output_path.parent) as directory,
            ExitStack() as stack,
        ):
            staged = Path(directory) / output_path.name
            template = str(staged).replace("%", "%%") + ".%(ext)s"
            opts = {**base_opts, "outtmpl": template}
            kind = "video" if base_opts["final_ext"] == "mp4" else "audio"
            encoding = None
            if on_progress is not None:
                if kind == "video":
                    encoding = EncodingProgress(
                        staged.parent / "progress.log", on_progress
                    )
                    stack.callback(encoding.stop)
                opts.update(self._progress_hooks(kind, on_progress, encoding))
            for key in ("progress_hooks", "postprocessor_hooks"):
                opts[key] = [*opts.get(key, []), self._stop_if_cancelled]
            if kind == "video":
                opts["postprocessor_args"] = self._encoder_args(encoding)
            with YoutubeDL(cast("Any", opts)) as ydl:
                validated = self._validated_info(ydl, video_id, info)
                if not ydl.process_ie_result(validated, download=True):
                    raise PostProcessingError("Media conversion failed")
            ext = base_opts["final_ext"]
            if ext == "m4a" and not Path(f"{staged}.m4a").is_file():
                ext = "mp3"
            result = Path(f"{staged}.{ext}").replace(f"{output_path}.{ext}")
            if on_progress is not None:
                on_progress(kind, "finished", 100.0, None, None)
            return result

    @classmethod
    def _encoder_args(cls, encoding: EncodingProgress | None) -> dict[str, list[str]]:
        """Add options that must not decide whether saved media is still valid."""
        args = cls._DEFAULT_VIDEO_OPTS["postprocessor_args"]
        # Docker blocks the CPU lookup in x265, which then encodes without its
        # thread pool.
        extra = ["-x265-params", f"pools={os.process_cpu_count() or 1}"]
        if encoding is not None:
            extra += encoding.arguments()
        return {**args, _ENCODER_ARGS: [*args[_ENCODER_ARGS], *extra]}

    @staticmethod
    def _progress_hooks(
        kind: str, callback: ProgressCallback, encoding: EncodingProgress | None = None
    ) -> dict[str, Any]:
        def number(value: object) -> float | None:
            if isinstance(value, (int, float)) and math.isfinite(value) and value >= 0:
                return float(value)
            return None

        def download_hook(data: Mapping[str, Any]) -> None:
            if data.get("status") == "downloading":
                downloaded = number(data.get("downloaded_bytes"))
                total = number(data.get("total_bytes")) or number(
                    data.get("total_bytes_estimate")
                )
                percent = (
                    min(downloaded / total * 100, 100.0)
                    if downloaded is not None and total
                    else None
                )
                callback(
                    kind,
                    "downloading",
                    percent,
                    number(data.get("speed")),
                    number(data.get("eta")),
                )
            elif data.get("status") == "finished":
                callback(kind, "processing", None, None, None)

        def postprocessor_hook(data: Mapping[str, Any]) -> None:
            converting = data.get("postprocessor") == "VideoConvertor"
            if data.get("status") == "started":
                stage = "encoding" if converting else "processing"
                callback(kind, stage, None, None, None)
                if converting and encoding:
                    encoding.start(data.get("info_dict", {}).get("duration"))
            elif converting and encoding and data.get("status") == "finished":
                encoding.stop()

        return {
            "progress_hooks": [download_hook],
            "postprocessor_hooks": [postprocessor_hook],
        }
