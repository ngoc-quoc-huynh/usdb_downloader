import sys
from pathlib import Path
from unittest.mock import ANY, AsyncMock, patch

import pytest

from usdb_downloader import main


@pytest.mark.parametrize(
    ("args", "expected_input", "expected_output"),
    [
        ([], "env input", "env output"),
        (["-i", "new input"], "new input", "env output"),
        (["--input-dir", "source", "--output-dir", "library"], "source", "library"),
    ],
)
def test_download_directories(
    monkeypatch: pytest.MonkeyPatch,
    args: list[str],
    expected_input: str,
    expected_output: str,
) -> None:
    monkeypatch.setenv("INPUT_DIR", "env input")
    monkeypatch.setenv("OUTPUT_DIR", "env output")
    monkeypatch.setattr(sys, "argv", ["usdb-downloader", *args])
    with patch.object(main, "_setup_logging"), patch.object(main, "App") as app:
        app.return_value.run = AsyncMock(return_value=None)
        main.main()
    app.assert_called_once_with(
        input_dir=Path(expected_input), output_dir=Path(expected_output), console=ANY
    )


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
