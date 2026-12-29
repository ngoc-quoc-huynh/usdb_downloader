from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from usdb_downloader.parser import File, Parser

if TYPE_CHECKING:
    from pathlib import Path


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


def test_iter_files_yields_nothing(parser: Parser) -> None:
    assert list(parser.iter_files()) == []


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


def test_iter_files_yields_single_file(parser: Parser, input_path: Path) -> None:
    test_file_path = input_path / "Test - My Song.txt"
    _create_test_file(
        path=test_file_path,
        content="""
    #ARTIST:Test
    #TITLE:My Song
    #VIDEO:v=dQw4w9WgXcQ
    : 0 1 2 My
    : 3 4 5 Song
    """,
    )

    files = list(parser.iter_files())

    assert len(files) == 1
    assert files[0] == File(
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
            ": 3 4 5 Song",
        ],
    )


def test_iter_files_reports_decode_error_and_continues(
    parser: Parser,
    input_path: Path,
) -> None:
    unreadable_path = input_path / "Unreadable.txt"
    unreadable_path.write_bytes(b"\xff")
    valid_path = input_path / "Valid.txt"
    _create_test_file(valid_path, "#VIDEO:v=dQw4w9WgXcQ")
    errors: list[Path] = []

    files = list(parser.iter_files(on_error=lambda path, _: errors.append(path)))

    assert [file.name for file in files] == ["Valid"]
    assert errors == [unreadable_path]


def test_iter_files_continues_after_read_error_without_callback(
    parser: Parser,
    input_path: Path,
) -> None:
    (input_path / "Unreadable.txt").mkdir()
    valid_path = input_path / "Valid.txt"
    _create_test_file(valid_path, "#VIDEO:v=dQw4w9WgXcQ")

    files = list(parser.iter_files())

    assert [file.name for file in files] == ["Valid"]


def test_iter_files_yields_multiple_files(parser: Parser, input_path: Path) -> None:
    _create_test_file(
        path=input_path / "Test - My Song.txt",
        content="""
    #ARTIST:Test
    #TITLE:My Song
    #VIDEO:v=dQw4w9WgXcQ
    : 0 1 2 My
    : 3 4 5 Song
    """,
    )
    _create_test_file(
        path=input_path / "Test - Your Song.txt",
        content="""
       #ARTIST:Test
       #TITLE:Your Song
       #VIDEO:v=eQw4w9WgXcQ
       : 0 1 2 Your
       : 3 4 5 Song
       """,
    )

    files = list(parser.iter_files())

    assert len(files) == 2
    expected_song1 = File(
        name="Test - Your Song",
        video_id="eQw4w9WgXcQ",
        headers={
            "ARTIST": "Test",
            "COVER": "Test - Your Song.jpg",
            "MP3": "Test - Your Song.mp3",
            "TITLE": "Your Song",
            "VIDEO": "Test - Your Song.mp4",
        },
        lyrics=[
            ": 0 1 2 Your",
            ": 3 4 5 Song",
        ],
    )
    assert expected_song1 in files
    expected_song2 = File(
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
            ": 3 4 5 Song",
        ],
    )
    assert expected_song2 in files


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


def test_parse_file_correctly(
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


def test_parse_file_returns_none_when_video_id_is_missing(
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
    : 0 1 2 My
    : 3 4 5 Song
    """,
    )

    file = parser._parse_file(test_file_path)

    assert file is None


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
