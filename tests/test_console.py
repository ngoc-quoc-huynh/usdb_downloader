from __future__ import annotations

import logging
from io import StringIO
from unittest.mock import patch

from rich.console import Console as RichConsole

from usdb_downloader.console import Console, _batch_line, _transfer_line
from usdb_downloader.main import _TerminalFormatter
from usdb_downloader.progress import BatchProgress, LibraryProgress, Track


def test_print_song_error_displays_markup_like_filename_literally() -> None:
    output = StringIO()
    console = Console(enabled=True)
    console._console = RichConsole(file=output, force_terminal=False)

    console.print_song_error("Failed to read input file [bold]Unreadable[/bold].txt")

    assert "Failed to read input file [bold]Unreadable[/bold].txt" in output.getvalue()


def test_song_names_and_paths_are_literal() -> None:
    output = StringIO()
    console = Console(enabled=True)
    console._console = RichConsole(file=output, force_terminal=False, width=160)
    name = "Artist :smile: [/bold] [link=bad]Title[/link]"

    console.print_header(name, name, "1")
    console.print_song_start(1, 1, name)
    console.print_search_cover(name, "https://example.invalid")
    console.print_failure(name)

    assert output.getvalue().count(name) == 5
    assert "\n  │  └─ https://example.invalid\n" in output.getvalue()


def test_transfer_metrics_fit_terminal_and_omit_unknown_values() -> None:
    wide = _transfer_line("video", "downloading", 42.9, 2**20, 65, 80).plain
    assert "42%" in wide
    assert "1.00 MiB/s" in wide
    assert "ETA 01:05" in wide
    assert len(wide) <= 80
    narrow = _transfer_line("audio", "downloading", 50, 2**20, 0, 40).plain
    assert "50%" in narrow and "ETA 00:00" in narrow
    assert len(narrow) <= 40
    unknown = _transfer_line("video", "downloading", None, None, None, 80)
    assert unknown.plain.endswith("Video    Downloading")


def test_encoding_shows_playback_speed_and_its_own_eta() -> None:
    line = _transfer_line("video", "encoding", 25, 0.5, 90, 80).plain
    assert "Encoding     25%" in line
    download = _transfer_line("audio", "downloading", 50, 2**20, 90, 80).plain
    for column in ("%", "█", "ETA"):
        assert line.index(column) == download.index(column)
    assert "0.50x  ETA 01:30" in line
    assert "MiB/s" not in line


def test_redirected_progress_only_prints_stage_changes() -> None:
    output = StringIO()
    console = Console(enabled=True)
    console._console = RichConsole(file=output, force_interactive=False)
    with console.download_progress("example") as update:
        assert update is not None
        update("audio", "downloading", 10, None, None)
        update("video", "downloading", 30, None, None)
        update("audio", "downloading", 95, None, None)
        update("video", "processing", None, None, None)
    assert output.getvalue().count("Downloading") == 2
    assert "Video  Processing" in output.getvalue()
    assert "\x1b" not in output.getvalue()


@patch.dict("os.environ", TERM="xterm")
def test_live_progress_keeps_both_tracks_and_clears_transfer_estimates() -> None:
    output = StringIO()
    console = Console(enabled=True)
    console._console = RichConsole(
        file=output,
        force_terminal=True,
        force_interactive=True,
        width=80,
        color_system=None,
    )
    with console.download_progress("example") as update:
        assert update is not None
        update("audio", "finished", 100, None, None)
        update("video", "downloading", 45, 2**20, 12)
        update("video", "processing", None, None, None)
    result = output.getvalue()
    assert "Audio    ✓ Finished" in result
    assert "Video    Processing" in result
    assert "ETA" not in result.split("Video    Processing")[-1]
    assert "Media ready in" in result


def test_live_tracks_form_a_tree_in_line_with_the_overall_bar() -> None:
    console = Console(enabled=True)
    console._console = RichConsole(file=StringIO(), force_interactive=True, width=80)
    with (
        patch("usdb_downloader.console.Live") as live,
        patch("usdb_downloader.console.monotonic", return_value=0) as clock,
    ):
        console.print_song_count(2)
        console.print_song_start(1, 2, "Song")
        with console.download_progress("example") as update:
            assert update is not None
            clock.return_value = 183
            update("audio", "finished", None, None, None)
            update("video", "encoding", 54.7, 1.93, 141)
            display = live.call_args.kwargs["get_renderable"]().plain
    assert display.splitlines() == [
        "  │  ├─ Audio    ✓ Finished",
        "  │  ├─ Video    Encoding     54% ██████████▉─────────       1.93x  ETA 02:21",
        "  │  └─ Elapsed  03:03",
        "",
        "  └─ Overall                31.6% ██████▎───────────── 0/2 done  ETA ~07:45",
    ]


def test_disabled_progress_skips_hooks() -> None:
    with Console(enabled=False).download_progress("example") as update:
        assert update is None


def test_replaygain_updates_one_spinner_on_narrow_terminals() -> None:
    console = Console(True)
    console._console = RichConsole(file=StringIO(), force_interactive=True, width=32)
    console.print_song_count(1)
    with patch("usdb_downloader.console.Live") as live, console.batch_progress():
        render = live.call_args.kwargs["get_renderable"]
        with console.print_song_step_spinner("Checking ReplayGain") as update:
            spinner = render().renderables[0]
            assert spinner.text.plain == "Checking ReplayGain"
            refresh = live.return_value.__enter__.return_value.refresh
            refresh.reset_mock()
            update("Analyzing loudness")
            refresh.assert_called_once()
            assert render().renderables[0] is spinner
            assert spinner.text.plain == "Analyzing loudness"
            assert "ETA" not in render().renderables[-1].plain
        live.assert_called_once()


def test_update_progress_shows_each_stage_on_one_line() -> None:
    console = Console(True)
    console._console = RichConsole(file=StringIO(), force_interactive=True, width=40)
    with (
        patch("usdb_downloader.console.Live") as live,
        console.update_progress() as report,
    ):
        line = live.call_args.args[0]
        spinner = line.renderable
        assert line.left == 5
        assert live.call_args.kwargs["transient"]
        assert spinner.text.plain == "Downloading"
        report("Downloading", 42.9)
        assert spinner.text.plain.startswith("Downloading  42% █")
        assert len(spinner.text) <= 33
        report("Unpacking", None)
        assert spinner.text.plain == "Unpacking"


def test_verbose_replaygain_steps_are_logged_without_a_spinner() -> None:
    console = Console(False)
    with patch("usdb_downloader.console.logger") as logger:
        with console.print_song_step_spinner("Checking ReplayGain") as update:
            update("Analyzing loudness")
        console.print_song_step("ReplayGain tags written (-4.20 dB)")
    assert [entry.args[1] for entry in logger.info.call_args_list] == [
        "Checking ReplayGain",
        "Analyzing loudness",
        "ReplayGain tags written (-4.20 dB)",
    ]


def test_slow_audio_sets_lower_bound_on_batch_eta() -> None:
    console = Console(True)
    console._console = RichConsole(file=StringIO(), force_interactive=True, width=80)
    with (
        patch("usdb_downloader.console.Live") as live,
        patch("usdb_downloader.console.monotonic", return_value=0) as clock,
    ):
        console.print_song_count(2)
        console.print_song_start(1, 2, "Song")
        with console.batch_progress(), console.download_progress("demo") as update:
            assert update is not None
            render = live.call_args.kwargs["get_renderable"]
            clock.return_value = 20
            update("audio", "downloading", 20, 20000, 120)
            update("video", "encoding", 80, 1, 5)
            assert "ETA ~04:20" in render().plain
            update("video", "finished", 100, None, None)
            assert "ETA ~04:20" in render().plain


def test_terminal_controls_are_escaped_in_song_output() -> None:
    output = StringIO()
    console = Console(True)
    console._console = RichConsole(file=output, force_terminal=False, width=200)
    name = "Title\x1b[31m\nFake\r\x9b\u202e[bold]Song[/bold]"
    console.print_song_start(1, 1, name)
    console.print_song_error(name)
    console.print_summary(0, failures=[(name, "Failed")])
    assert (
        output.getvalue().count(r"Title\x1b[31m\nFake\r\x9b\u202e[bold]Song[/bold]")
        == 3
    )


def test_long_eta_fits_narrow_terminal() -> None:
    for width in (32, 40, 56, 79, 80):
        line = _transfer_line("video", "encoding", 50, 0.72, 3700, width)
        assert len(line.plain) <= width
        assert "1:01:40" in line.plain


def test_verbose_logging_keeps_filename_on_one_line() -> None:
    record = logging.LogRecord(
        "test", logging.INFO, "", 1, "Song %s", ("A\nB\x1b",), None
    )
    assert _TerminalFormatter().format(record) == r"Song A\nB\x1b"


def test_skips_are_separate_from_failures_and_safe_to_display() -> None:
    output = StringIO()
    console = Console(True)
    console._console = RichConsole(file=output, force_terminal=False, width=100)
    console.print_summary(0, failures=[], skipped=["[red]No ID\n.txt"])
    result = output.getvalue()
    assert "Failed: 0" in result and "Failed songs" not in result
    assert "Skipped (1)" in result and "Missing or invalid YouTube ID" in result
    assert r"[red]No ID\n.txt" in result


def test_summary_lists_every_failed_filename_and_reason_literally() -> None:
    output = StringIO()
    console = Console(enabled=True)
    console._console = RichConsole(file=output, force_interactive=False, width=100)
    failures = [
        ("[bold]Song[/bold] :smile:.txt", "Invalid UTF-8 text"),
        ("Other.txt", "Video download failed (HTTP 403)"),
    ]
    console.print_summary(0, failures=failures)
    summary = output.getvalue()
    assert "Failed: 2" in summary
    for name, reason in failures:
        assert f"{name} — {reason}" in summary
    assert "Overall" not in summary


def test_live_batch_progress_advances_across_tracks_and_retries() -> None:
    console = Console(enabled=True)
    console._console = RichConsole(file=StringIO(), force_interactive=True, width=80)
    console.print_song_count(10)
    console.print_song_start(4, 10, "Example")
    with (
        patch("usdb_downloader.console.Live") as live,
        console.download_progress("example") as update,
    ):
        assert update is not None
        render = live.call_args.kwargs["get_renderable"]
        assert "30.0%" in render().plain
        update("audio", "finished", 100, None, None)
        update("video", "downloading", 50, None, None)
        assert "31.5%" in render().plain
        update("video", "retrying", None, None, None)
        update("video", "downloading", 10, None, None)
        assert "31.5%" in render().plain
        update("video", "encoding", 50, 0.5, 120)
        rows = render().plain.splitlines()
        assert "Elapsed" in rows[-3]
        assert rows[-2] == ""
        overall = rows[-1]
        assert "35.9%" in overall and "3/10 done" in overall
        assert "█" in overall and "─" in overall
        update("video", "finished", 100, None, None)
        assert "39.9%" in render().plain


def test_overall_bar_fits_narrow_terminal_and_reserves_completion() -> None:
    batch = BatchProgress(total=10, started=0, index=10)
    batch.saving = True
    line = _batch_line(batch, width=40).plain
    assert "99.9%" in line and "█" in line
    assert len(line) <= 40


def test_one_live_footer_spans_download_failure_cache_and_save() -> None:
    output = StringIO()
    console = Console(enabled=True)
    console._console = RichConsole(file=output, force_interactive=True, width=80)
    console.print_song_count(2)
    with patch("usdb_downloader.console.Live") as live, console.batch_progress():
        render = live.call_args.kwargs["get_renderable"]
        assert live.call_args.kwargs["transient"]
        console.print_song_start(1, 2, "First")
        with console.download_progress("example") as update:
            assert update is not None
            update("video", "downloading", 50, None, None)
            assert "Overall" in render().plain.splitlines()[-1]
        console.print_song_error("Download failed")
        assert "50.0%" in render().plain
        console.print_song_start(2, 2, "Cached")
        assert "50.0%" in render().plain
        with console.print_song_step_spinner("Saving song files"):
            assert "99.5%" in render().renderables[-1].plain
        console.print_song_success()
        assert "100%" in render().plain
        live.assert_called_once()
    console.print_summary(1, failures=[("Song.txt", "Failed")])
    assert "Downloaded: 0  ·  Cached: 1" in output.getvalue()
    assert "Average" not in output.getvalue()


def test_batch_eta_uses_encoding_time_then_completed_song_average() -> None:
    batch = BatchProgress(total=10, started=0, song_started=0)
    with patch("usdb_downloader.console.monotonic", return_value=120):
        assert "Estimating" in _batch_line(batch).plain
        # Two minutes elapsed and three left implies five minutes per song.
        assert (
            "ETA ~48:00"
            in _batch_line(batch, tracks={"video": Track("encoding", 40, 1, 180)}).plain
        )
        batch.index = 4
        batch.samples = 3
        batch.sample_seconds = 1800
        assert "30%  3/10 done  ETA ~1:08:00" in _batch_line(batch).plain
        assert (
            "ETA ~1:03:00"
            in _batch_line(batch, tracks={"video": Track("encoding", 40, 1, 180)}).plain
        )
        batch.index = 10
        assert (
            "ETA ~03:00"
            in _batch_line(batch, tracks={"video": Track("encoding", 40, 1, 180)}).plain
        )
        batch.saving = True
        assert "ETA" not in _batch_line(batch).plain


def test_library_eta_uses_average_time_of_finished_songs() -> None:
    progress = LibraryProgress(total=4, started=0)
    with patch("usdb_downloader.console.monotonic") as clock:
        clock.return_value = 30
        assert "0%  0/4 done  Estimating" in _batch_line(progress).plain
        progress.start_song(2, 60)
        clock.return_value = 80
        assert "25%  1/4 done  ETA ~02:40" in _batch_line(progress).plain
        # A song slower than average must not reduce the time for later songs.
        clock.return_value = 200
        assert "ETA ~02:00" in _batch_line(progress).plain
        # Nothing is left to estimate when the last song is slower than average.
        progress.start_song(4, 240)
        clock.return_value = 400
        assert _batch_line(progress).plain.endswith("3/4 done  ")


def test_library_progress_has_no_gap_for_track_bars() -> None:
    progress = LibraryProgress(total=300, started=0)
    assert _batch_line(progress, 80).plain.startswith("  └─ Overall   0.0% ─")
    progress.start_song(38, 60)
    assert _batch_line(progress, 80).plain.startswith("  └─ Overall  12.3% █")


def test_long_spinner_messages_stay_on_one_line() -> None:
    console = Console(True)
    console._console = RichConsole(file=StringIO(), force_interactive=True, width=30)
    with (
        patch("usdb_downloader.console.Live") as live,
        console.print_song_step_spinner("Decoding " + "long " * 20) as update,
    ):
        spinner = live.call_args.kwargs["get_renderable"]().renderables[0]
        for message in ("Decoding", "Checking"):
            assert spinner.text.plain.startswith(message)
            assert spinner.text.plain.endswith("…") and len(spinner.text) == 28
            update("Checking " + "long " * 20)


def test_cached_and_failed_songs_count_without_skewing_batch_eta() -> None:
    output = StringIO()
    console = Console(enabled=True)
    console._console = RichConsole(file=output, force_interactive=False)
    with patch("usdb_downloader.console.monotonic") as clock:
        clock.return_value = 0
        console.print_song_count(5)
        console.print_song_start(1, 5, "Cached")
        console.print_song_success()
        console.print_song_start(2, 5, "Failed")
        with console.download_progress("example"):
            clock.return_value = 5
        console.print_song_error("Download failed")
        console.print_song_start(3, 5, "Downloaded")
        with console.download_progress("example"):
            clock.return_value = 125
        console.print_song_success()
        console.print_song_start(4, 5, "Next")
        assert "40%  2/5 done  Estimating" in output.getvalue()
        assert "60%  3/5 done  ETA ~04:00" in output.getvalue()
        console.print_song_success()
        console.print_song_start(5, 5, "Last")
        console.print_song_success()
        console.print_summary(4, failures=[("Song.txt", "Failed")])
        summary = output.getvalue().split("Summary:")[-1]
        assert "Overall" not in summary
        assert "Successful: 4" in summary and "Failed: 1" in summary
        assert "Downloaded: 1  ·  Cached: 3" in summary
        assert "Total time: 02:05" in summary
        assert "Average per downloaded song: 02:00" in summary


def _redirected() -> tuple[Console, StringIO]:
    output = StringIO()
    console = Console(enabled=True)
    console._console = RichConsole(file=output, force_interactive=False, width=100)
    return console, output


def test_problems_found_before_the_first_song_are_not_tree_branches() -> None:
    console, output = _redirected()
    console.print_warning("A.txt", "Shares YouTube ID x with B.txt")
    console.print_song_error("[bold]Bad[/bold].txt — Invalid UTF-8 text")
    console.print_song_count(1)
    console.print_song_start(1, 1, "A")
    console.print_song_error("A.txt — Video is private")
    lines = output.getvalue().splitlines()
    assert lines[:4] == [
        "⚠ A.txt — Shares YouTube ID x with B.txt",
        "✗ [bold]Bad[/bold].txt — Invalid UTF-8 text",
        "",
        "Found 1 song to process",
    ]
    assert "  └─ ✗ A.txt — Video is private" in lines


def test_library_tree_colors_only_the_name_and_marks() -> None:
    output = StringIO()
    console = Console(enabled=True)
    console._console = RichConsole(
        file=output,
        force_terminal=True,
        color_system="standard",
        no_color=False,
        width=100,
    )
    console.library_song(
        "[bold]A[/bold].txt", [("warning", "One, [red]or[/red]\n"), ("failed", "Two")]
    )
    assert output.getvalue().splitlines() == [
        "\x1b[36m[bold]A[/bold].txt\x1b[0m",
        "  ├─ \x1b[33m⚠\x1b[0m One, [red]or[/red]\\n",
        "  └─ \x1b[31m✗\x1b[0m Two",
    ]


def test_redirected_song_steps_stay_in_one_tree() -> None:
    console, output = _redirected()
    with patch("usdb_downloader.console.monotonic", return_value=0) as clock:
        console.print_song_count(1)
        console.print_song_start(1, 1, "Song")
        with console.download_progress("example") as update:
            assert update is not None
            update("audio", "downloading", None, None, None)
            update("video", "finished", None, None, None)
            clock.return_value = 41
        console.print_song_success()
    assert output.getvalue().splitlines()[2:] == [
        "Processing 1/1: Song",
        "  ├─ Overall  0%  0/1 done  Estimating…",
        "  ├─ Fetching YouTube media (example)",
        "  │  ├─ Audio  Downloading",
        "  │  ├─ Video  Finished",
        "  │  └─ Elapsed  00:41",
        "  └─ ✓ Completed",
        "",
    ]


def test_interrupted_batch_counts_the_remaining_songs() -> None:
    console, output = _redirected()
    console.print_song_count(3)
    console.print_song_start(1, 3, "First")
    console.print_song_success()
    console.print_song_start(2, 3, "Second")
    console.print_song_step("⚠ Stopping…")
    console.print_summary(1)
    lines = output.getvalue().splitlines()
    start = lines.index("Summary:")
    assert lines[start - 2 : start] == ["  ├─ ⚠ Stopping…", ""]
    assert "  Not processed: 2" in lines[start:]


def test_empty_input_explains_what_to_do_before_the_summary() -> None:
    console, output = _redirected()
    console.print_song_count(0)
    console.print_summary(0, skipped=["Song.txt"])
    lines = output.getvalue().splitlines()
    assert lines[0].startswith("⚠ No valid song files")
    assert "-i" in lines[1]
    assert lines[2:4] == ["", "Summary:"]
