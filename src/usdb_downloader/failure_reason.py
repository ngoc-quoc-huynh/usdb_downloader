from __future__ import annotations

import re
from textwrap import shorten
from typing import TYPE_CHECKING, Final

from yt_dlp.networking.exceptions import RequestError
from yt_dlp.utils import ExtractorError, PostProcessingError, YoutubeDLError

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

# Part of YouTube's answer, and what to show instead.
_KNOWN_ANSWERS: Final[Mapping[str, str]] = {
    "not a bot": "YouTube is blocking requests; try again later",
    "rate-limited": "too many requests; try again in an hour",
    "confirm your age": "age-restricted video",
    "Private video": "private video",
}
_STREAMS: Final[Mapping[str, str]] = {
    "audio": "separate audio track",
    "video": "WebM video up to 1080p",
}


def failure_reason(error: Exception, kind: str | None = None) -> str:
    """Explain a yt-dlp error to someone who does not know yt-dlp.

    `kind` is the stream that was being downloaded, or None for the lookup.
    """
    problems = list(_nested(error))
    step = f"{kind.title()} download" if kind else "YouTube lookup"
    if kind and any(isinstance(problem, PostProcessingError) for problem in problems):
        step = f"{kind.title()} conversion"
    detail = _detail(problems, kind)
    return f"{step} failed ({detail})" if detail else f"{step} failed"


def _nested(error: BaseException | None) -> Iterator[BaseException]:
    # yt-dlp wraps the actual problem in its own errors.
    while error:
        yield error
        error = error.__cause__ or error.__context__


def _detail(problems: list[BaseException], kind: str | None) -> str:
    detail = ""
    for problem in problems:
        match problem:
            case RequestError():
                return _network_detail(str(problem))
            case OSError():
                return problem.strerror or detail
            case ExtractorError():
                detail = _message_detail(problem.orig_msg, kind)
                if problem.cause is None:
                    # YouTube's own answer says more than any error before it.
                    return detail
            case PostProcessingError():
                detail = _ffmpeg_detail(str(problem))
            case YoutubeDLError():
                detail = _message_detail(str(problem), kind)
            case _:
                pass
    return detail


def _message_detail(message: str, kind: str | None) -> str:
    # A broken transfer arrives as text only, without the original error.
    if "Got error:" in message:
        return _network_detail(message)
    # yt-dlp can skip formats on its own, so this says nothing about the video.
    if kind and "Requested format is not available" in message:
        return f"YouTube offered no {_STREAMS[kind]}; try again later"
    for part, detail in _KNOWN_ANSWERS.items():
        if part in message:
            return detail
    # yt-dlp's hints mention its own command line, which this tool does not have.
    return _short(message.removeprefix("ERROR: ").partition("Use --")[0])


def _network_detail(message: str) -> str:
    # Never show the message itself. It can contain the private media link.
    if status := re.search(r"HTTP Error (\d+)", message):
        return f"HTTP {status[1]}"
    return "timed out" if "timed out" in message else "connection problem"


def _ffmpeg_detail(message: str) -> str:
    if "ffmpeg not found" in message:
        return "FFmpeg is not installed"
    # Any other last line is FFmpeg's progress or a bare "Conversion failed!".
    return _short(message) if message.startswith("Error") else ""


def _short(message: str) -> str:
    return shorten(message, 200, placeholder="…").rstrip(".")
