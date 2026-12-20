from __future__ import annotations

from io import StringIO

from rich.console import Console as RichConsole

from usdb_downloader.console import Console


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
