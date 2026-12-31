import sys
from io import StringIO
from pathlib import Path
from unittest.mock import ANY, AsyncMock, patch

import pytest
from rich.console import Console as RichConsole

from usdb_downloader import main, updates


@pytest.mark.parametrize(
    ("args", "expected_input", "expected_output"),
    [
        ([], "env input", "env output"),
        (["-i", "new input"], "new input", "env output"),
        (["--input-dir", "source", "--output-dir", "library"], "source", "library"),
    ],
)
def test_download_directories(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    args: list[str],
    expected_input: str,
    expected_output: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    Path(expected_input).mkdir()
    monkeypatch.setenv("INPUT_DIR", "env input")
    monkeypatch.setenv("OUTPUT_DIR", "env output")
    monkeypatch.setattr(sys, "argv", ["usdb-downloader", *args])
    with patch.object(main, "_setup_logging"), patch.object(main, "App") as app:
        app.return_value.run = AsyncMock(return_value=None)
        app.return_value.failures = []
        main.main()
    app.assert_called_once_with(
        input_dir=Path(expected_input), output_dir=Path(expected_output), console=ANY
    )


@pytest.mark.parametrize(
    ("failures", "error", "code"),
    [([("Song.txt", "Private")], None, 1), ([], KeyboardInterrupt, 130)],
    ids=["failed", "interrupted"],
)
def test_incomplete_downloads_have_an_exit_code(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failures: list[tuple[str, str]],
    error: type[BaseException] | None,
    code: int,
) -> None:
    monkeypatch.setattr(sys, "argv", ["usdb-downloader", "-i", str(tmp_path)])
    with (
        patch.object(main, "_setup_logging"),
        patch.object(main, "App") as app,
        pytest.raises(SystemExit) as result,
    ):
        app.return_value.run = AsyncMock(return_value=None, side_effect=error)
        app.return_value.failures = failures
        main.main()
    assert result.value.code == code


def test_missing_input_names_the_folder_and_the_option(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["usdb-downloader", "-i", "songs"])
    with (
        patch.object(main, "_setup_logging"),
        patch.object(main, "App", side_effect=AssertionError("Downloader started")),
        pytest.raises(SystemExit) as result,
    ):
        main.main()
    assert result.value.code == 1
    assert capsys.readouterr().out.splitlines() == [
        "",
        "✗ Input directory not found: songs",
        "  Create it and add USDB .txt files, or use -i to pick another folder.",
    ]


def test_default_directories(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("INPUT_DIR", raising=False)
    monkeypatch.delenv("OUTPUT_DIR", raising=False)
    monkeypatch.setattr(sys, "argv", ["usdb-downloader"])
    args = main._parse_args()
    assert args.input_dir == Path("songs/input")
    assert args.output_dir == Path("songs/output")


@pytest.mark.parametrize(
    ("variable", "args"),
    [
        (None, ["--normalize-only", "-o", ""]),
        ("OUTPUT_DIR", ["--normalize-only"]),
        ("INPUT_DIR", []),
    ],
)
def test_empty_directory_cannot_select_current_folder(
    monkeypatch: pytest.MonkeyPatch, variable: str | None, args: list[str]
) -> None:
    if variable:
        monkeypatch.setenv(variable, "")
    monkeypatch.setattr(sys, "argv", ["usdb-downloader", *args])
    with pytest.raises(SystemExit) as result:
        main._parse_args()
    assert result.value.code == 2


def test_offline_command_ignores_input_and_accepts_explicit_current_folder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INPUT_DIR", "")
    monkeypatch.setenv("OUTPUT_DIR", "")
    monkeypatch.setattr(sys, "argv", ["usdb-downloader", "--normalize-only", "-o", "."])
    assert main._parse_args().output_dir == Path()


def test_deep_requires_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["usdb-downloader", "--deep"])
    with pytest.raises(SystemExit) as result:
        main._parse_args()
    assert result.value.code == 2


@pytest.mark.parametrize(
    ("answer", "tty", "install"),
    [("y", True, True), ("", True, False), ("n", True, False), ("y", False, False)],
)
def test_update_requires_interactive_consent(
    monkeypatch: pytest.MonkeyPatch, answer: str, tty: bool, install: bool
) -> None:
    release = updates.Release("v3.0.0", "sha256:" + "1" * 64)
    monkeypatch.setattr(sys, "argv", ["usdb-downloader", "--update"])
    with (
        patch.object(main, "_setup_logging"),
        patch.object(main, "App", side_effect=AssertionError("Downloader started")),
        patch.object(updates, "latest", return_value=release),
        patch.object(updates, "install") as update,
        patch.object(sys.stdin, "isatty", return_value=tty),
        patch.object(main.Console, "interactive", True),
        patch("rich.console.Console.input", return_value=answer) as prompt,
        pytest.raises(SystemExit) as result,
    ):
        main.main()
    assert result.value.code == 0
    assert prompt.called == tty
    if install:
        update.assert_called_once_with(release, ANY)
    else:
        update.assert_not_called()


_RELEASE = updates.Release("v99.0.0", "sha256:" + "1" * 64)


def _update_output(*, latest: object, install: object = None) -> list[str]:
    output = StringIO()
    console = main.Console(enabled=True)
    console._console = RichConsole(
        file=output,
        force_terminal=True,
        force_interactive=True,
        color_system="standard",
        no_color=False,
        width=100,
    )
    with (
        patch.object(main, "_app_version", "2.0.0"),
        patch.object(updates, "latest", side_effect=[latest]),
        patch.object(updates, "install", side_effect=[install]),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch("rich.console.Console.input", return_value="y"),
        patch("usdb_downloader.console.Live"),
    ):
        main._update(console)
    return output.getvalue().splitlines()


@pytest.mark.parametrize(
    ("install", "result"),
    [
        (None, "\x1b[32m✓ Updated to v99.0.0. Ready for your next run.\x1b[0m"),
        (updates.UpdateError("Bad [bold]."), "\x1b[31m✗ Bad [bold].\x1b[0m"),
        (
            OSError("private"),
            "\x1b[31m✗ Update failed. Check your connection and folder access.\x1b[0m",
        ),
    ],
    ids=["success", "rejected", "unexpected"],
)
def test_update_steps_look_like_song_steps(install: object, result: str) -> None:
    assert _update_output(latest=_RELEASE, install=install)[-2:] == [
        "  ├─ Updating to v99.0.0",
        f"  └─ {result}",
    ]


@pytest.mark.parametrize(
    ("latest", "result"),
    [
        (None, "\x1b[32m✓ USDB Downloader v2.0.0 is up to date.\x1b[0m"),
        (updates.UpdateError("No release."), "\x1b[31m✗ No release.\x1b[0m"),
        (
            OSError("private"),
            "\x1b[31m✗ Could not check for updates. Check your connection.\x1b[0m",
        ),
    ],
    ids=["current", "failed", "offline"],
)
def test_update_check_result_has_no_tree_without_steps(
    latest: object, result: str
) -> None:
    assert _update_output(latest=latest) == ["Checking for updates…", result]


@pytest.mark.parametrize("digest", [_RELEASE.digest, None], ids=["portable", "source"])
def test_every_installation_gets_the_same_update_heading(digest: str | None) -> None:
    lines = _update_output(latest=updates.Release("v99.0.0", digest))
    assert lines[1] == "\x1b[1;36mUpdate available · v2.0.0 → v99.0.0\x1b[0m"
    assert _RELEASE.url in lines[2]
