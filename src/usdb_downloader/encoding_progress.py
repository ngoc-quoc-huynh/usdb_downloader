from __future__ import annotations

import math
from threading import Event, Thread
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from usdb_downloader.progress import ProgressCallback


def _positive(value: object) -> float | None:
    try:
        number = float(str(value))
    except ValueError:
        return None
    return number if math.isfinite(number) and number > 0 else None


class EncodingProgress:
    """Read FFmpeg's latest complete progress record while yt-dlp runs it."""

    def __init__(self, path: Path, callback: ProgressCallback) -> None:
        self.path = path
        self._callback = callback
        self._stop = Event()
        self._thread: Thread | None = None

    def arguments(self, args: Mapping[str, list[str]]) -> dict[str, list[str]]:
        key = "videoconvertor+ffmpeg_o"
        return {**args, key: [*args[key], "-progress", f"file:{self.path.absolute()}"]}

    def start(self, duration: object) -> None:
        seconds = _positive(duration)
        if seconds and self._thread is None:
            self._stop.clear()
            self._thread = Thread(target=self._watch, args=(seconds,))
            self._thread.start()

    def stop(self) -> None:
        if self._thread is not None:
            self._stop.set()
            self._thread.join()
            self._thread = None

    def _watch(self, duration: float) -> None:
        while not self._stop.wait(0.5):
            self._report(duration)
        self._report(duration)

    def _report(self, duration: float) -> None:
        try:
            with self.path.open("rb") as stream:
                # Bound each read even for very long encodes.
                size = stream.seek(0, 2)
                stream.seek(max(0, size - 4096))
                tail = stream.read(4096).decode("ascii", errors="replace")
        except OSError:
            return
        record, marker, _ = tail.rpartition("progress=")
        if not marker:
            return
        latest = record.rpartition("progress=")[2]
        fields = dict(line.split("=", 1) for line in latest.splitlines() if "=" in line)
        micros = _positive(fields.get("out_time_us"))
        if micros is None:
            return
        position = micros / 1_000_000
        speed = _positive(fields.get("speed", "").removesuffix("x"))
        remaining = max(0.0, duration - position)
        eta = remaining / speed if speed and remaining else None
        # Metadata durations can be rounded. Only the worker confirms completion.
        percent = min(99.0, position / duration * 100)
        if eta is not None and not math.isfinite(eta):
            eta = None
        self._callback("video", "encoding", percent, speed, eta)
