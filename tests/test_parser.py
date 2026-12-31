from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest

from usdb_downloader.parser import (
    MAX_SONG_BYTES,
    File,
    Parser,
    SongInputError,
    SongReadError,
)


@pytest.fixture
def input_path(tmp_path: Path) -> Path:
    return tmp_path / "input"


@pytest.fixture
def output_path(tmp_path: Path) -> Path:
    return tmp_path / "output"


@pytest.fixture
def parser(input_path: Path, output_path: Path) -> Parser:
    input_path.mkdir()
    return Parser(input_dir=input_path, output_dir=output_path)


def _create_test_file(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")


def test_local_headers_skip_leading_blank_lines(tmp_path: Path) -> None:
    song = tmp_path / "song.txt"
    song.write_text("\n  \n#MP3:main.mp3\n")
    assert Parser.local_headers(song) == {"MP3": "main.mp3"}


def test_local_audio_ignores_empty_and_out_of_header_fields(tmp_path: Path) -> None:
    song = tmp_path / "song.txt"
    song.write_text("#VERSION:1.0.0\n#MP3:main.mp3\n#AUDIO: \n\n#AUDIO:other.mp3\n")
    headers = Parser.local_headers(song)
    assert headers is not None
    assert Parser.local_audio(headers) == "main.mp3"


def test_mixed_case_audio_points_to_saved_track(
    parser: Parser, input_path: Path, output_path: Path
) -> None:
    source = input_path / "song.txt"
    source.write_text("#VERSION:1.0.0\n#audio:old.mp3\n#VIDEO:v=dQw4w9WgXcQ\n")
    parser.write_file(parser.read_song(source), audio=input_path / "song.m4a")
    headers = Parser.local_headers(output_path / "song" / "song.txt")
    assert headers is not None
    assert headers["AUDIO"] == headers["MP3"] == "song.m4a"


def test_write_file(parser: Parser, output_path: Path) -> None:
    file = File(
        name="Test - My Song",
        video_id="dQw4w9WgXcQ",
        headers={
            "ARTIST": "Test",
            "COVER": "Test - My Song.jpg",
            "MP3": "Test - My Song.mp3",
            "TITLE": "My Song",
            "VIDEO": "Test - My Song.mp4",
        },
        lyrics=[
            ": 0 1 2 My",
            ": 3 4 5 Song ",
        ],
    )

    parser.write_file(file)

    output_file = output_path / "Test - My Song" / "Test - My Song.txt"
    assert output_file.exists()

    lines = output_file.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "#ARTIST:Test"
    assert lines[1] == "#COVER:Test - My Song.jpg"
    assert lines[2] == "#MP3:Test - My Song.mp3"
    assert lines[3] == "#TITLE:My Song"
    assert lines[4] == "#VIDEO:Test - My Song.mp4"
    assert lines[5] == ": 0 1 2 My"
    assert lines[6] == ": 3 4 5 Song "


def test_write_file_with_complex_name(parser: Parser, output_path: Path) -> None:
    file = File(
        name="Test feat. You - My Song",
        video_id="dQw4w9WgXcQ",
        headers={
            "ARTIST": "Test feat. You",
            "TITLE": "My Song",
        },
        lyrics=[],
    )

    parser.write_file(file)

    song_dir = output_path / "Test feat. You - My Song"
    assert song_dir.exists()

    output_file = song_dir / "Test feat. You - My Song.txt"
    assert output_file.exists()


def test_parse_file_overwrites_existing_headers(
    parser: Parser,
    input_path: Path,
) -> None:
    test_file_path = input_path / "Test - My Song.txt"
    _create_test_file(
        path=test_file_path,
        content="""
#ARTIST:Test
#TITLE:My Song
#YEAR:2025
#LANGUAGE:English
#BPM:120
#GAP:390
#VIDEO:v=dQw4w9WgXcQ
#COVER:Test - Your Song.jpg
#MP3:Test - Your Song.mp3
: 0 1 2 My
: 3 4 5 Song
""",
    )

    file = parser._parse_file(test_file_path)

    assert file == File(
        name="Test - My Song",
        video_id="dQw4w9WgXcQ",
        headers={
            "ARTIST": "Test",
            "BPM": "120",
            "COVER": "Test - My Song.jpg",
            "GAP": "390",
            "LANGUAGE": "English",
            "MP3": "Test - My Song.mp3",
            "TITLE": "My Song",
            "VIDEO": "Test - My Song.mp4",
            "YEAR": "2025",
        },
        lyrics=[
            ": 0 1 2 My",
            ": 3 4 5 Song",
        ],
    )


@pytest.mark.parametrize("video_gap_first", [True, False])
def test_parse_file_preserves_video_gap(
    parser: Parser,
    input_path: Path,
    video_gap_first: bool,
) -> None:
    video_header = "#VIDEO:v=dQw4w9WgXcQ"
    video_gap_header = "#VIDEOGAP:0"
    headers = (
        [video_gap_header, video_header]
        if video_gap_first
        else [video_header, video_gap_header]
    )
    test_file_path = input_path / "Test - My Song.txt"
    _create_test_file(path=test_file_path, content="\n".join(headers))

    file = parser._parse_file(test_file_path)

    assert file is not None
    assert file.video_id == "dQw4w9WgXcQ"
    assert file.headers["VIDEOGAP"] == "0"


def test_write_file_preserves_timing_and_lyrics(
    parser: Parser, input_path: Path, output_path: Path
) -> None:
    source = input_path / "Test - My Song.txt"
    _create_test_file(
        source,
        "#BPM:120\n#GAP:390\n#VIDEOGAP:1.25\n#END:123456\n"
        "#VIDEO:v=dQw4w9WgXcQ\n: 0 4 60 My\n- 4 8\n: 8 4 62 Song\nE\n",
    )

    file = parser._parse_file(source)
    assert file is not None
    parser.write_file(file)

    lines = (
        (output_path / source.stem / source.name)
        .read_text(encoding="utf-8")
        .splitlines()
    )
    assert "#BPM:120" in lines
    assert "#GAP:390" in lines
    assert "#VIDEOGAP:1.25" in lines
    assert "#END:123456" in lines
    assert "#MP3:Test - My Song.mp3" in lines
    assert "#VIDEO:Test - My Song.mp4" in lines
    assert lines[-4:] == [": 0 4 60 My", "- 4 8", ": 8 4 62 Song", "E"]


@pytest.mark.parametrize(
    "line,expected",
    [
        ("#VIDEO:a=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("#VIDEO:v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("#VIDEO:a=dQw4w9WgXcQ, other properties", "dQw4w9WgXcQ"),
        ("#VIDEO: no id here", None),
        ("#VIDEO:  v=-Ab_cd1234_, other properties", "-Ab_cd1234_"),
        ("#VIDEO:https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=15", "dQw4w9WgXcQ"),
        ("#VIDEO:other=1;v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("#VIDEO:v=fWNaR-rxAicMORE", None),
        ("#VIDEO:a=fWNaR-rxAic_", None),
        ("#VIDEO:data=fWNaR-rxAic", None),
        ("#VIDEO:foo_v=fWNaR-rxAic", None),
        ("#VIDEO:v=short", None),
    ],
)
def test_extract_video_id(line: str, expected: str | None) -> None:
    assert Parser._extract_video_id(line) == expected


def test_iter_sources_skips_read_errors_without_callback(
    parser: Parser, input_path: Path
) -> None:
    (input_path / "Unreadable.txt").mkdir()
    valid = input_path / "Valid.txt"
    valid.write_text("#VIDEO:v=dQw4w9WgXcQ\n", encoding="utf-8")

    assert list(parser.iter_sources()) == [valid]


@pytest.mark.parametrize("first", ["#VIDEO:v=dQw4w9WgXcQ", "#BPM:120"])
def test_utf8_bom_preserves_first_header(
    parser: Parser, input_path: Path, first: str
) -> None:
    source = input_path / "song.txt"
    other = "#BPM:120" if first.startswith("#VIDEO") else "#VIDEO:v=dQw4w9WgXcQ"
    source.write_text(f"{first}\n{other}\n: 0 1 1 Hi\n", encoding="utf-8-sig")

    assert list(parser.iter_sources()) == [source]
    song = parser.read_song(source)
    assert song.headers["BPM"] == "120"
    assert song.lyrics == [": 0 1 1 Hi"]


def test_songs_are_processed_in_alphabetical_order(
    parser: Parser, input_path: Path
) -> None:
    sources = [input_path / f"{name}.txt" for name in "ABC"]
    for source in sources:
        source.write_text("#VIDEO:v=dQw4w9WgXcQ\n", encoding="utf-8")
    with patch.object(Path, "glob", return_value=iter(sources[::-1])):
        assert list(parser.iter_sources()) == sources


def test_source_scan_matches_parser_and_reloads_current_song(
    parser: Parser, input_path: Path
) -> None:
    valid = input_path / "Song.txt"
    valid.write_text(
        "#VIDEO:v=invalid\n  #VIDEO:v=dQw4w9WgXcQ\n: old", encoding="utf-8"
    )
    (input_path / "Invalid.txt").write_text(
        "#VIDEO:v=dQw4w9WgXcQ\n#VIDEO:invalid", encoding="utf-8"
    )
    broken = input_path / "Broken.txt"
    broken.write_bytes(b"#VIDEO:v=dQw4w9WgXcQ\n\xff")
    errors: list[Path] = []
    sources = parser.iter_sources(on_error=lambda path, _: errors.append(path))
    assert list(sources) == [valid]
    assert errors == [broken]
    valid.write_text("#VIDEO:v=eQw4w9WgXcQ\n: new", encoding="utf-8")
    song = parser.read_song(valid)
    assert song.video_id == "eQw4w9WgXcQ"
    assert song.lyrics == [": new"]


def test_song_size_limit_applies_to_scan_and_reload(
    parser: Parser, input_path: Path
) -> None:
    source = input_path / "song.txt"
    prefix = b"#VIDEO:v=dQw4w9WgXcQ\n:"
    source.write_bytes(prefix + b"x" * (MAX_SONG_BYTES - len(prefix)))
    assert list(parser.iter_sources()) == [source]
    assert parser.read_song(source).video_id == "dQw4w9WgXcQ"

    with source.open("ab") as stream:
        stream.write(b"x")
    errors: list[OSError | UnicodeError] = []
    assert (
        list(parser.iter_sources(on_error=lambda _, error: errors.append(error))) == []
    )
    assert len(errors) == 1
    assert isinstance(errors[0], SongInputError)
    assert str(errors[0]) == "Song file exceeds 8 MiB"
    with pytest.raises(SongReadError) as result:
        parser.read_song(source)
    assert isinstance(result.value.__cause__, SongInputError)
    assert str(result.value.__cause__) == "Song file exceeds 8 MiB"


@pytest.mark.parametrize("kind", ["directory", "symlink", "fifo"])
def test_nonregular_songs_are_rejected_before_opening(
    parser: Parser, input_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    source = input_path / "unsafe.txt"
    if kind == "directory":
        source.mkdir()
    elif kind == "symlink":
        target = input_path.parent / "target.txt"
        target.write_text("#VIDEO:v=dQw4w9WgXcQ\n", encoding="utf-8")
        try:
            source.symlink_to(target)
        except OSError:
            pytest.skip("Symlinks unavailable")
    else:
        mkfifo = getattr(os, "mkfifo", None)
        if mkfifo is None:
            pytest.skip("FIFOs unavailable")
        mkfifo(source)

    def unexpected_open(*args: object) -> int:
        raise AssertionError("Nonregular input must not be opened")

    monkeypatch.setattr(os, "open", unexpected_open)
    errors: list[OSError | UnicodeError] = []
    assert (
        list(parser.iter_sources(on_error=lambda _, error: errors.append(error))) == []
    )
    assert len(errors) == 1
    assert isinstance(errors[0], SongInputError)
    assert str(errors[0]) == "Expected a regular song file"
    with pytest.raises(SongReadError) as result:
        parser.read_song(source)
    assert isinstance(result.value.__cause__, SongInputError)


def test_song_replaced_during_open_is_rejected(
    parser: Parser, input_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = input_path / "song.txt"
    other = input_path / "other.txt"
    source.write_text("#VIDEO:v=dQw4w9WgXcQ\n", encoding="utf-8")
    other.write_text("#VIDEO:v=eQw4w9WgXcQ\n", encoding="utf-8")
    original_open = os.open

    def replacement_open(path: Path, flags: int) -> int:
        return original_open(other, flags)

    monkeypatch.setattr(os, "open", replacement_open)
    with pytest.raises(SongInputError, match="Song file changed while reading"):
        parser._parse_file(source)


@pytest.mark.parametrize("newline", ["\n", "\r", "\r\n"])
def test_song_newlines_and_bom_are_preserved(
    parser: Parser, input_path: Path, newline: str
) -> None:
    source = input_path / "song.txt"
    source.write_bytes(
        newline.join(["\ufeff#VIDEO:v=dQw4w9WgXcQ", "#TITLE:é", ": 0 1 1 Hi"]).encode()
    )
    song = parser.read_song(source)
    assert song.headers["TITLE"] == "é"
    assert song.lyrics == [": 0 1 1 Hi"]
