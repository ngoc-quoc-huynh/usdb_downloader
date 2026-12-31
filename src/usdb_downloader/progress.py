"""Batch timing and progress estimates, independent of terminal rendering."""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import ClassVar, NamedTuple

type ProgressCallback = Callable[
    [str, str, float | None, float | None, float | None], None
]

TRANSFER_WEIGHT = 10
SAVE_WEIGHT = 1
ENCODING_WEIGHT = 100 - 2 * TRANSFER_WEIGHT - SAVE_WEIGHT


class Track(NamedTuple):
    stage: str
    percent: float | None
    speed: float | None
    eta: float | None

    def contribution(self, kind: str) -> float:
        fraction = (self.percent or 0) / 100
        if self.stage == "downloading":
            return TRANSFER_WEIGHT * fraction
        if self.stage == "encoding":
            return TRANSFER_WEIGHT + ENCODING_WEIGHT * fraction
        if self.stage == "finished" and kind == "video":
            return TRANSFER_WEIGHT + ENCODING_WEIGHT
        if self.stage in ("processing", "finished"):
            return TRANSFER_WEIGHT
        return 0


@dataclass
class BatchProgress:
    # Whether a song has audio and video tracks with their own progress.
    has_tracks: ClassVar[bool] = True

    total: int
    started: float
    index: int = 1
    song_started: float = 0
    samples: int = 0
    sample_seconds: float = 0
    downloading: bool = False
    saving: bool = False
    finished: bool = False
    _points: dict[str, float] = field(default_factory=dict[str, float])

    def start_song(self, index: int, now: float) -> None:
        self.index = index
        self.song_started = now
        self.downloading = self.saving = self.finished = False
        self._points.clear()

    def update(self, kind: str, track: Track) -> None:
        # Retries and revised file sizes must not move the bar backwards.
        self._points[kind] = max(self._points.get(kind, 0), track.contribution(kind))

    def finish_song(self, now: float, *, success: bool) -> None:
        if success and self.downloading:
            self.samples += 1
            self.sample_seconds += now - self.song_started
        self.finished = True
        self.saving = False

    @property
    def done(self) -> int:
        return self.index if self.finished else self.index - 1

    @property
    def percent(self) -> float:
        current = 100 - SAVE_WEIGHT if self.saving else sum(self._points.values())
        return (100 * self.done + (0 if self.finished else current)) / self.total

    def eta(self, now: float, tracks: dict[str, Track] | None = None) -> float | None:
        elapsed = now - self.song_started
        future = self.total - self.index
        average = self.sample_seconds / self.samples if self.samples else None
        if self.finished or self.saving:
            if self.saving and self.downloading:
                average = (self.sample_seconds + elapsed) / (self.samples + 1)
            return average * future if average and future else None

        # Parallel transfers overlap. A video download ETA excludes encoding,
        # so use it only as a lower bound until encoding starts.
        tracks = tracks or {}
        remaining = max((t.eta or 0 for t in tracks.values()), default=0)
        video = tracks.get("video")
        if video and video.stage in ("encoding", "finished") and remaining:
            average = average or elapsed + remaining
        elif average is not None:
            remaining = max(remaining, average - elapsed)
        else:
            return None
        return remaining + future * average if remaining > 0 else None


class LibraryProgress(BatchProgress):
    """Progress of a library scan, measured in finished songs."""

    has_tracks = False

    def eta(self, now: float, tracks: dict[str, Track] | None = None) -> float | None:
        if not self.done:
            return None
        average = (self.song_started - self.started) / self.done
        current = max(0, average - (now - self.song_started))
        return current + (self.total - self.index) * average
