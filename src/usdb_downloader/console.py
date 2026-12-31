from __future__ import annotations

import logging
import sys
from contextlib import contextmanager
from math import floor
from threading import Lock
from time import monotonic
from typing import TYPE_CHECKING, Any

from rich.console import Console as RichConsole
from rich.console import Group
from rich.live import Live
from rich.markup import escape as escape_markup
from rich.padding import Padding
from rich.prompt import Confirm
from rich.spinner import Spinner
from rich.text import Text

from usdb_downloader.progress import BatchProgress, LibraryProgress, Track

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Sequence

    from usdb_downloader.progress import ProgressCallback

logger = logging.getLogger(__name__)

_COMPACT_WIDTH = 56
_ALIGNED_WIDTH = 79  # Track bars have their full width from here on.
_BAR_WIDTH = 22
_LIBRARY_MARKS = {
    "passed": ("✓", "green"),
    "warning": ("⚠", "yellow"),
    "failed": ("✗", "red"),
}


def safe_text(value: str) -> str:
    """Keep control characters visible without letting them affect the terminal."""
    return "".join(ch if ch.isprintable() else repr(ch)[1:-1] for ch in value)


def escape(value: str) -> str:
    return escape_markup(safe_text(value))


def _duration(seconds: float) -> str:
    minutes, seconds_left = divmod(int(seconds), 60)
    if minutes >= 60:
        return f"{minutes // 60}:{minutes % 60:02}:{seconds_left:02}"
    return f"{minutes:02}:{seconds_left:02}"


def _bar(percent: float, available: int) -> Text:
    # Eighth-cell increments keep small changes visible on long queues.
    cells = min(32, available - 2)
    if cells < 4:
        return Text("  ")
    full, part = divmod(floor(percent * cells * 8 / 100), 8)
    filled = "█" * full + " ▏▎▍▌▋▊▉"[part].strip()
    bar = Text(f" {filled}", style="cyan")
    bar.append("─" * (cells - len(filled)) + " ", style="dim")
    return bar


def _batch_line(
    batch: BatchProgress, width: int = 0, tracks: dict[str, Track] | None = None
) -> Text:
    now = monotonic()
    if batch.done == batch.total:
        elapsed = _duration(now - batch.started)
        line = Text("  Overall  100%", style="bold white")
        line.append(_bar(100, width - len(line) - len(elapsed) - 8))
        line.append(f"Elapsed {elapsed}", style="default")
        return line

    percent = batch.percent
    label = f"{floor(percent * 10) / 10:.1f}" if width else str(int(percent))
    compact = 0 < width < _COMPACT_WIDTH
    # Without a width, the song's steps are printed below this line.
    prefix = "Overall " if compact else f"  {'└' if width else '├'}─ Overall  "
    if width >= _ALIGNED_WIDTH:
        # Line up with the percentages in `_transfer_line`.
        label = label.rjust(32 - len(prefix) if batch.has_tracks else 4)
    line = Text(f"{prefix}{label}%", style="bold white")
    detail = Text() if compact else Text(f"{batch.done}/{batch.total} done  ")
    eta = batch.eta(now, tracks)
    if eta:
        detail.append(f"ETA ~{_duration(eta)}", "cyan")
    elif eta is None and not batch.saving:
        detail.append("Estimating…")
    reserved = 13 if compact else 21 + 2 * len(str(batch.total))
    available = (
        min(_BAR_WIDTH, width - len(line) - reserved)
        if width >= _ALIGNED_WIDTH
        else width - len(prefix) - 5 - reserved
    )
    line.append(_bar(percent, available))
    if not width or len(line) + len(detail) <= width:
        line.append(detail)
    return line


def _transfer_line(
    kind: str,
    stage: str,
    percent: float | None,
    speed: float | None,
    eta: float | None,
    width: int,
) -> Text:
    compact = width < _COMPACT_WIDTH
    prefix = f"{kind.title()} " if compact else f"  │  ├─ {kind.title():7}  "
    line = Text(prefix)
    if stage not in ("downloading", "encoding"):
        style = {"finished": "green", "failed": "red"}.get(stage, "cyan")
        line.append(
            "✓ Finished" if stage == "finished" else stage[:1].upper() + stage[1:],
            style,
        )
        return line

    action = stage.capitalize()
    if width < 36:
        action = "Download" if stage == "downloading" else "Encode"
    line.append(action if compact or percent is None else action.ljust(11))
    if percent is not None:
        line.append(f" {int(percent):3}%", "bold cyan")
    timing = f"  ETA {_duration(eta)}" if eta is not None else ""
    if len(line) + len(timing) > width and eta is not None:
        timing = f" {_duration(eta)}"
    rate = ""
    if speed and not compact:
        value = (
            f"{speed:.2f}x" if stage == "encoding" else f"{speed / 1024**2:.2f} MiB/s"
        )
        rate = f"{value:>11}"
    if percent is not None and not compact:
        available = width - len(line) - max(11, len(rate)) - 13
        line.append(_bar(percent, min(_BAR_WIDTH, available)))
    if rate and len(line) + len(rate) + len(timing) <= width:
        line.append(rate)
    if len(line) + len(timing) <= width:
        line.append(timing)
    line.truncate(width)
    return line


class Console:
    def __init__(self, enabled: bool) -> None:
        self._console = RichConsole(highlight=False)
        self._enabled = enabled
        self._batch: BatchProgress | None = None
        self._live: Live | None = None
        self._activity: Callable[[], Text | Group] | None = None
        self._listed = False

    def _render(self) -> Text | Group:
        activity = self._activity
        if activity:
            return activity()
        if self._batch:
            return Text.assemble("\n", _batch_line(self._batch, self._console.width))
        return Text()

    @contextmanager
    def batch_progress(self) -> Generator[None]:
        if not self._batch or not self._enabled or not self._console.is_interactive:
            yield
            return
        with Live(
            console=self._console, get_renderable=self._render, transient=True
        ) as live:
            self._live = live
            try:
                yield
            finally:
                self._live = None

    @contextmanager
    def library_progress(self, total: int) -> Generator[Callable[[], None]]:
        """Show overall progress. Call the yielded function after each song."""
        if not total or not self._enabled or not self._console.is_interactive:
            yield lambda: None
            return
        now = monotonic()
        batch = self._batch = LibraryProgress(total, now, song_started=now)
        try:
            with self.batch_progress():
                yield lambda: batch.start_song(batch.index + 1, monotonic())
        finally:
            self._batch = None

    @contextmanager
    def _show(self, render: Callable[[], Text | Group]) -> Generator[None]:
        if self._live is None:
            with Live(console=self._console, get_renderable=render, transient=True):
                yield
            return
        self._activity = render
        try:
            self._live.refresh()
            yield
        finally:
            self._activity = None
            self._live.refresh()

    def _print(self, *args: Any, **kwargs: Any) -> None:
        if self._enabled:
            self._console.print(*args, emoji=False, **kwargs)

    def _print_listed(self, message: str, style: str = "") -> None:
        """Print a line that belongs to no song's tree."""
        self._print(Text(safe_text(message), style=style))
        self._listed = True

    def _end_list(self) -> None:
        if self._listed:
            self._print()
        self._listed = False

    @property
    def interactive(self) -> bool:
        return self._console.is_interactive

    def update_status(self, message: str) -> None:
        self._console.print(Text(message))

    @contextmanager
    def update_progress(self) -> Generator[Callable[[str, float | None], None]]:
        """Show the current stage of an update on a temporary line."""
        spinner = Spinner("dots")

        def report(stage: str, percent: float | None) -> None:
            text = Text(stage)
            if percent is not None:
                text.append(f" {int(percent):3}%", "bold cyan")
                available = self._console.width - len(text) - 8
                text.append(_bar(percent, min(_BAR_WIDTH, available)))
            spinner.update(text=text)

        report("Downloading", None)
        line = Padding.indent(spinner, 5)
        with Live(line, console=self._console, transient=True):
            yield report

    def update_result(self, message: str, *, success: bool, nested: bool) -> None:
        line = Text("  └─ " if nested else "")
        mark, style = ("✓", "green") if success else ("✗", "red")
        line.append(f"{mark} {message}", style=style)
        self._console.print(line)

    def update_available(self, installed: str, tag: str, url: str) -> None:
        self._console.print(
            Text(f"Update available · v{installed} → {tag}", style="bold cyan")
        )
        self._console.print(Text(url, style=f"link {url}"))

    def confirm_update(self) -> bool:
        if not (self.interactive and sys.stdin and sys.stdin.isatty()):
            return False
        try:
            return Confirm.ask("Update now?", default=False, console=self._console)
        except EOFError:
            return False

    def print_header(self, input_dir: Any, output_dir: Any, app_version: str) -> None:
        self._print("\n[bold cyan]🎵 USDB Downloader[/bold cyan]")
        self._print(f"Version: {escape(app_version)}")
        self._print(f"Input directory: {escape(str(input_dir))}")
        self._print(f"Output directory: {escape(str(output_dir))}\n")

    def print_song_count(self, count: int) -> None:
        self._batch = BatchProgress(count, monotonic()) if count else None
        if self._batch:
            self._batch.song_started = self._batch.started
        self._end_list()
        if count > 0:
            noun = "song" if count == 1 else "songs"
            self._print(f"[bold]Found {count} {noun} to process[/bold]\n")
        else:
            self._print("[yellow]⚠ No valid song files found to process[/yellow]")
            self._print(
                "  Add USDB .txt files with a YouTube ID, or use -i to pick another"
                " folder.\n"
            )

    def print_song_start(self, idx: int, total: int, name: str) -> None:
        if self._batch:
            self._batch.start_song(idx, monotonic())
        self._print(
            f"[bold]Processing {idx}/{total}:[/bold] [cyan]{escape(name)}[/cyan]"
        )
        if self._batch and not self._console.is_interactive:
            self._print(_batch_line(self._batch))

    def print_song_step(self, message: str) -> None:
        if not self._enabled:
            logger.info("%s", safe_text(message))
        elif self._batch:
            self._print(f"  ├─ {escape(message)}")
        else:
            self._print_listed(message)

    @contextmanager
    def download_progress(self, video_id: str) -> Generator[ProgressCallback | None]:
        if not self._enabled:
            yield None
            return

        self.print_song_step(f"Fetching YouTube media ({video_id})")
        if self._batch:
            self._batch.downloading = True
        started = monotonic()
        lock = Lock()
        states: dict[str, Track] = {}

        def update(
            kind: str,
            stage: str,
            percent: float | None,
            speed: float | None,
            eta: float | None,
        ) -> None:
            with lock:
                previous = states.get(kind)
                states[kind] = Track(stage, percent, speed, eta)
                if self._batch:
                    self._batch.update(kind, states[kind])
            if not self._console.is_interactive and (
                previous is None or previous.stage != stage
            ):
                self._print(f"  │  ├─ {kind.title()}  {stage[:1].upper() + stage[1:]}")

        def render() -> Text:
            width = self._console.width
            with lock:
                snapshot = states.copy()
                overall = (
                    _batch_line(self._batch, width, snapshot) if self._batch else None
                )
            display = Text()
            for kind in ("audio", "video"):
                if kind in snapshot:
                    display.append(_transfer_line(kind, *snapshot[kind], width))
                    display.append("\n")
            prefix = "" if width < _COMPACT_WIDTH else "  │  └─ "
            display.append(f"{prefix}Elapsed  {_duration(monotonic() - started)}")
            if overall:
                display.append("\n\n")
                display.append(overall)
            return display

        if self._console.is_interactive:
            with self._show(render):
                yield update
                if self._batch:
                    self._batch.saving = True
            self.print_song_step(f"Media ready in {_duration(monotonic() - started)}")
        else:
            yield update
            self._print(f"  │  └─ Elapsed  {_duration(monotonic() - started)}")

    def print_song_success(self, message: str = "Completed") -> None:
        self._finish_song(success=True)
        self._print(f"  └─ [green]✓ {escape(message)}[/green]\n")

    def _finish_song(self, *, success: bool) -> None:
        if self._batch:
            self._batch.finish_song(monotonic(), success=success)
            if self._live:
                self._live.refresh()

    def print_song_error(self, message: str) -> None:
        self._finish_song(success=False)
        if not self._enabled:
            logger.error("%s", safe_text(message))
        elif self._batch:
            self._print(f"  └─ [red]✗ {escape(message)}[/red]\n")
        else:
            self._print_listed(f"✗ {message}", "red")

    def print_summary(
        self,
        processed: int,
        *,
        failures: Sequence[tuple[str, str]] = (),
        skipped: Sequence[str] = (),
    ) -> None:
        batch = self._batch
        remaining = batch.total - batch.done if batch else 0
        if remaining:
            self._print()  # The interrupted song has no closing line.
        self._print("[bold]Summary:[/bold]")
        self._print(f"  [green]✓ Successful: {processed}[/green]")
        self._print_problem_count("Failed", len(failures), "✗", "red")
        self._print_remaining(remaining)
        if batch:
            self._print(
                f"  Downloaded: {batch.samples}  ·  Cached: {processed - batch.samples}"
            )
            self._print(f"  Total time: {_duration(monotonic() - batch.started)}")
            if batch.samples:
                average = _duration(batch.sample_seconds / batch.samples)
                self._print(f"  Average per downloaded song: {average}")
        self._print_failures(failures)
        if skipped:
            self._print(
                f"\n[bold yellow]Skipped ({len(skipped)})[/bold yellow]"
                " · Missing or invalid YouTube ID"
            )
            for name in skipped:
                self._print(Text(f"  • {safe_text(name)}"))
        self._print()

    def _print_remaining(self, count: int) -> None:
        if count:
            self._print(f"  Not processed: {count}")

    def _print_failures(self, failures: Sequence[tuple[str, str]]) -> None:
        if failures:
            self._print("\n[bold red]Failed songs[/bold red]")
            for name, reason in failures:
                line = Text("  ✗ ", style="red")
                line.append(safe_text(name), style="bold default")
                line.append(f" — {safe_text(reason)}", style="default")
                self._print(line)

    def _print_problem_count(
        self, label: str, count: int, mark: str, style: str
    ) -> None:
        if count:
            self._print(Text(f"  {mark} {label}: {count}", style=style))
        else:
            self._print(f"  {label}: 0")

    def print_interrupt(self) -> None:
        self._print("\n[yellow]⚠ Interrupted by user[/yellow]")

    def print_warning(self, name: str, reason: str) -> None:
        if not self._enabled:
            logger.warning("%s — %s", safe_text(name), safe_text(reason))
            return
        self._print_listed(f"⚠ {name} — {reason}", "yellow")

    def library_song(self, name: str, results: Sequence[tuple[str, str]]) -> None:
        """Print a song with its (status, message) results as a tree."""
        self._print_listed(name, "cyan")
        for idx, (status, message) in enumerate(results, 1):
            mark, style = _LIBRARY_MARKS[status]
            line = Text("  └─ " if idx == len(results) else "  ├─ ")
            line.append(mark, style)
            line.append(f" {safe_text(message)}")
            self._print(line)

    def library_summary(
        self,
        passed: int,
        warnings: int,
        failures: Sequence[tuple[str, str]],
        remaining: int = 0,
    ) -> None:
        self._end_list()
        self._print("[bold]Summary:[/bold]")
        self._print(f"  [green]✓ Passed: {passed}[/green]")
        self._print_problem_count("Warnings", warnings, "⚠", "yellow")
        self._print_problem_count("Failed", len(failures), "✗", "red")
        self._print_remaining(remaining)
        self._print_failures(failures)

    def print_failure(self, message: str, hint: str = "") -> None:
        self._print(f"\n[red]✗ {escape(message)}[/red]")
        if hint:
            self._print(f"  {escape(hint)}")

    @contextmanager
    def print_song_step_spinner(self, message: str) -> Generator[Callable[[str], None]]:
        if self._enabled and self._console.is_interactive:

            def one_line(label: str) -> Text:
                text = Text(safe_text(label))
                text.truncate(self._console.width - 2, overflow="ellipsis")
                return text

            spinner = Spinner("dots", text=one_line(message))
            if self._batch and self._batch.has_tracks:
                self._batch.saving = True

            def update(label: str) -> None:
                spinner.update(text=one_line(label))
                if self._live:
                    self._live.refresh()

            def render() -> Group:
                if self._batch:
                    return Group(
                        spinner, Text(), _batch_line(self._batch, self._console.width)
                    )
                return Group(spinner)

            with self._show(render):
                yield update
        else:
            self.print_song_step(message)
            yield self.print_song_step

    def print_search_cover(self, name: str, url: str) -> None:
        url = safe_text(url)
        if self._console.is_interactive:
            link = Text("Search for cover art ↗", style=f"underline cyan link {url}")
            self._print(Text("  ├─ ") + link)
        else:
            self.print_song_step(f"Search for cover art for {name}")
            self._print(Text(f"  │  └─ {url}"))
