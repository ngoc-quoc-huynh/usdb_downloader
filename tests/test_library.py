import shutil
import subprocess
import sys
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import pytest
from rich.console import Console as RichConsole

from usdb_downloader import audio_tags, library, main, media_pair, replaygain
from usdb_downloader.console import Console


def _run_offline(*args: str) -> None:
    with (
        patch.object(main, "_setup_logging"),
        patch.object(sys, "argv", ["usdb-downloader", *args]),
        patch.object(main, "App", side_effect=AssertionError("Downloader started")),
        pytest.raises(SystemExit) as result,
    ):
        main.main()
    assert result.value.code == 0


def _summary(output: str) -> list[str]:
    return [line.strip() for line in output.split("Summary:\n")[1].splitlines()]


def _tone(path: Path) -> None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg and ffprobe required")
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            "sine=d=1",
            str(path),
        ],
        check=True,
        timeout=15,
    )


def test_check_reads_local_headers_without_writes_or_downloads(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OUTPUT_DIR", str(tmp_path / "ignored"))
    song = tmp_path / "Artist" / "Track"
    song.mkdir(parents=True)
    _tone(song / "new.m4a")
    _tone(song / "old.mp3")
    replaygain.stage(song / "old.mp3", song)
    (song / "old.txt").write_text("#MP3:old.mp3\n#AUDIO:ignored.wav\n")
    (song / "new.txt").write_text(
        "\ufeff#VERSION:1.0.0\n#MP3:ignored.mp3\n#AUDIO:new.m4a\n#COVER:missing.jpg\n"
    )
    (song / "notes.txt").write_text("Notes")
    before = {p: p.stat().st_mtime_ns for p in song.iterdir()}
    _run_offline("--check", "--output-dir", str(tmp_path))
    output = capsys.readouterr().out
    assert _summary(output) == ["✓ Passed: 1", "⚠ Warnings: 1", "Failed: 0"]
    assert "ReplayGain" in output and "Cover file" in output
    assert before == {p: p.stat().st_mtime_ns for p in song.iterdir()}


def test_check_reports_unsafe_and_unreadable_files_and_continues(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "bad.txt").write_bytes(b"#TITLE:\xff")
    (tmp_path / "escape.txt").write_text("#MP3:../outside.mp3")
    (tmp_path / "link.txt").write_text("#MP3:linked.mp3")
    (tmp_path / "linked.mp3").symlink_to(tmp_path / "bad.txt")
    (tmp_path / "missing.txt").write_text("#MP3:absent.mp3")
    with patch.object(library, "_probe", side_effect=AssertionError("Unsafe probe")):
        assert library.run(tmp_path, Console(True)) == 1
    output = capsys.readouterr().out
    assert "Failed: 4" in output
    assert "UTF-8" in output and "plain file name" in output


def test_empty_and_broken_libraries_fail(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert library.run(tmp_path, Console(True)) == 1
    output = capsys.readouterr().out
    assert "✗ No UltraStar songs found" in output and "-o" in output
    (tmp_path / "song.txt").write_text("#MP3:broken.mp3")
    (tmp_path / "broken.mp3").write_bytes(b"not audio")
    with patch.object(library, "_probe", return_value=False):
        assert library.run(tmp_path, Console(True)) == 1
    assert "Unreadable or unsupported audio" in capsys.readouterr().out


@pytest.mark.parametrize("mode", [{}, {"deep": True}, {"normalize": True}])
def test_missing_ffmpeg_is_reported_once(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    mode: dict[str, bool],
) -> None:
    for name in ("one", "two"):
        (tmp_path / f"{name}.txt").write_text(f"#MP3:{name}.mp3")
        (tmp_path / f"{name}.mp3").write_bytes(b"audio")
    monkeypatch.setenv("PATH", str(tmp_path))
    assert library.run(tmp_path, Console(True), **mode) == 1
    assert capsys.readouterr().out.count("not installed") == 1


@pytest.mark.parametrize("name", ["video.flv", "video.wmv"])
def test_older_video_formats_are_supported(tmp_path: Path, name: str) -> None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg and ffprobe required")
    video = tmp_path / name
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=64x64:d=1", str(video)],
        check=True,
        timeout=15,
    )
    assert library._probe(video, "V:0")
    assert library._decode(video, "V:0")


def test_normalization_skips_oversized_index_and_continues(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    large = tmp_path / "large.m4a"
    good = tmp_path / "next.mp3"
    for track in (large, good):
        _tone(track)
        track.with_suffix(".txt").write_text(f"#MP3:{track.name}\n")
    before = large.read_bytes()
    # Exercise the MP4 index limit with a small file.
    monkeypatch.setattr(audio_tags._TagReader, "_remaining", 16)

    with patch.object(replaygain, "_measure", wraps=replaygain._measure) as measure:
        assert library.run(tmp_path, Console(True), normalize=True) == 1
        measure.assert_called_once_with(good)
    assert large.read_bytes() == before
    assert replaygain.inspect(good).ready
    output = capsys.readouterr().out
    assert _summary(output) == [
        "✓ Passed: 1",
        "Warnings: 0",
        "✗ Failed: 1",
        "",
        "Failed songs",
        "✗ large.txt — Could not add volume tags (ReplayGain)",
    ]


def test_deep_check_catches_damaged_aac_frames(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    audio = tmp_path / "song.m4a"
    _tone(audio)
    data = bytearray(audio.read_bytes())
    offset = data.index(b"mdat") + 4096
    data[offset : offset + 512] = b"\xff" * 512
    audio.write_bytes(data)
    (tmp_path / "song.txt").write_text("#MP3:song.m4a")
    assert library.run(tmp_path, Console(True)) == 0
    assert library.run(tmp_path, Console(True), deep=True) == 1
    assert "Unreadable or unsupported audio" in capsys.readouterr().out
    assert audio.read_bytes() == data


def test_deep_check_reports_shared_timeout_without_retrying(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "shared.mp3").write_bytes(b"audio")
    for chart in ("solo", "duet"):
        (tmp_path / f"{chart}.txt").write_text("#MP3:shared.mp3\n")
    with patch.object(
        library, "_decode", side_effect=subprocess.TimeoutExpired("ffmpeg", 600)
    ) as decode:
        assert library.run(tmp_path, Console(True), deep=True) == 1
        decode.assert_called_once_with(tmp_path / "shared.mp3", "a:0")
    output = capsys.readouterr().out
    assert output.count("└─ ✗ Timed out checking audio") == 2
    assert "Failed: 2" in output


def test_deep_check_decodes_each_shared_stream_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _tone(tmp_path / "song.m4a")
    _tone(tmp_path / "backing.mp3")
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=size=64x64:duration=1",
            "-c:v",
            "mpeg4",
            str(tmp_path / "video.mp4"),
        ],
        check=True,
        timeout=15,
    )
    for chart in ("solo", "duet"):
        (tmp_path / f"{chart}.txt").write_text(
            "#MP3:song.m4a\n#INSTRUMENTAL:backing.mp3\n#VIDEO:video.mp4"
        )
    before = {p: p.stat().st_mtime_ns for p in tmp_path.iterdir()}
    with patch.object(library, "_decode", wraps=library._decode) as decode:
        _run_offline("--check", "--deep", "-o", str(tmp_path))
        assert decode.call_count == 3
    output = capsys.readouterr().out
    assert "Unreadable" not in output and "Could not inspect" not in output
    assert "Overall" not in output
    assert before == {p: p.stat().st_mtime_ns for p in tmp_path.iterdir()}


@pytest.mark.parametrize(
    ("mode", "worker", "result"),
    [
        ({}, "_probe", True),
        ({"deep": True}, "_decode", True),
        ({"normalize": True}, "_normalize", None),
    ],
)
def test_library_modes_show_overall_progress(
    tmp_path: Path, mode: dict[str, bool], worker: str, result: bool | None
) -> None:
    for name in ("one", "two"):
        (tmp_path / f"{name}.txt").write_text(f"#MP3:{name}.mp3")
        (tmp_path / f"{name}.mp3").write_bytes(b"audio")
    (tmp_path / "broken.txt").write_bytes(b"#TITLE:\xff")
    (tmp_path / "notes.txt").write_text("Notes")
    console = Console(True)
    console._console = RichConsole(file=StringIO(), force_interactive=True, width=80)
    lines: list[str] = []

    with (
        patch("usdb_downloader.console.Live") as live,
        patch.object(library.shutil, "which", return_value="ffmpeg"),
        patch.object(library, worker) as work,
    ):

        def record(*_: object) -> bool | None:
            screen = RichConsole(file=StringIO(), width=80)
            with screen.capture() as capture:
                screen.print(live.call_args.kwargs["get_renderable"]())
            lines.append(capture.get())
            return result

        work.side_effect = record
        assert library.run(tmp_path, console, **mode) == 1
        live.assert_called_once()

    # The unreadable song counts, but the notes do not.
    assert "33.3%" in lines[0] and "1/3 done" in lines[0]
    assert "66.6%" in lines[1] and "2/3 done" in lines[1]


@pytest.mark.skipif(sys.platform == "win32", reason="Colons are reserved on Windows")
def test_offline_commands_accept_colons_in_local_filenames(tmp_path: Path) -> None:
    audio = tmp_path / "Artist - Title: Live.mp3"
    _tone(audio)
    audio.with_suffix(".txt").write_text(f"#MP3:{audio.name}\n")
    assert library.run(tmp_path, Console(True), normalize=True) == 0
    assert replaygain.inspect(audio).ready
    assert library.run(tmp_path, Console(True)) == 0


def test_instrumental_is_checked_and_tagged_once_beside_cached_main_track(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "Album"
    folder.mkdir()
    main_audio = tmp_path / "song.m4a"
    _tone(main_audio)
    replaygain.stage(main_audio, tmp_path)
    main_audio.with_suffix(".mp4").write_bytes(b"video")
    headers = "#MP3:song.m4a\n#INSTRUMENTAL:backing.mp3\n"
    main_audio.with_suffix(".txt").write_text(headers)
    media_pair.publish(main_audio.with_suffix(""), main_audio, folder, b"settings")
    backing = folder / "backing.mp3"
    _tone(backing)
    assert library.run(folder, Console(True)) == 0
    output = capsys.readouterr().out
    assert "instrumental" in output.lower() and "ReplayGain" in output
    (folder / "duet.txt").write_text(headers)
    before = {p: p.read_bytes() for p in folder.iterdir() if p != backing}
    with patch.object(replaygain, "_measure", wraps=replaygain._measure) as measure:
        assert library.run(folder, Console(True), normalize=True) == 0
        assert replaygain.inspect(backing).ready
        assert library.run(folder, Console(True), normalize=True) == 0
        measure.assert_called_once_with(backing)
    assert all(p.read_bytes() == data for p, data in before.items())


def test_optional_media_problems_warn_without_failing_the_song(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "song.txt").write_text("#MP3:a.mp3\n#VIDEO:v.mp4")
    (tmp_path / "a.mp3").write_bytes(b"audio")
    (tmp_path / "v.mp4").write_bytes(b"video")
    with (
        patch.object(
            library,
            "_probe",
            side_effect=[True, subprocess.TimeoutExpired("ffprobe", 15)],
        ),
        patch.object(replaygain, "inspect", side_effect=replaygain.ReplayGainError),
    ):
        assert library.run(tmp_path, Console(True)) == 0
    result = capsys.readouterr().out
    assert "Unreadable ReplayGain tags" in result and "video" in result
    assert "song.txt\n  ├─ ⚠ " in result and result.count("  └─ ⚠ ") == 1
    assert "Warnings: 1" in result


def test_offline_tagging_reuses_shared_track_and_never_creates_a_cache(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OUTPUT_DIR", str(tmp_path / "ignored"))
    audio = tmp_path / "shared.mp3"
    _tone(audio)
    for name in ("Duet", "Solo"):
        (tmp_path / f"{name}.txt").write_text("#MP3:shared.mp3\n")
    with patch.object(replaygain, "_measure", wraps=replaygain._measure) as measure:
        with patch.object(audio_tags, "read", wraps=audio_tags.read) as read:
            _run_offline("--normalize-only", "-o", ".")
            read.assert_called_once_with(audio.relative_to(tmp_path))
        assert replaygain.inspect(audio).ready
        tagged = audio.read_bytes()
        _run_offline("--normalize-only", "-o", ".")
        assert audio.read_bytes() == tagged
        measure.assert_called_once()
    assert capsys.readouterr().out.count("Passed: 1") == 2
    assert not (tmp_path / ".usdb-media.sha256").exists()


def test_shared_audio_warning_stays_local_to_the_song_folder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for folder in (tmp_path / "One", tmp_path / "Two"):
        folder.mkdir()
        (folder / "song.mp3").write_bytes(b"audio")
        (folder / "Duet.txt").write_text("#MP3:song.mp3")
    (tmp_path / "One" / "Solo.txt").write_text("#MP3:song.mp3")
    with (
        patch.object(library, "_probe", return_value=True),
        patch.object(replaygain, "inspect"),
    ):
        assert library.run(tmp_path, Console(True)) == 0
    result = capsys.readouterr().out
    assert "same audio file as Duet.txt" in result
    assert _summary(result) == ["✓ Passed: 2", "⚠ Warnings: 1", "Failed: 0"]


@pytest.mark.parametrize("damaged", [None, "track.mp4", ".usdb-media.sha256"])
def test_offline_cache_requires_verified_media(
    tmp_path: Path, damaged: str | None, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "Album"
    folder.mkdir()
    song = tmp_path / "track"
    _tone(song.with_suffix(".m4a"))
    song.with_suffix(".txt").write_text("#MP3:track.m4a\n#GAP:123")
    song.with_suffix(".mp4").write_bytes(b"video")
    media_pair.publish(song, song.with_suffix(".m4a"), folder, b"settings")
    if damaged:
        (folder / damaged).write_bytes(b"other")
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    status = library.run(folder, Console(True), normalize=True)
    after = {p.name: p.read_bytes() for p in folder.iterdir()}
    if damaged:
        assert status == 1
        assert "Could not verify downloaded files" in capsys.readouterr().out
        assert after == before
    else:
        assert status == 0
        assert {k for k in before if before[k] != after[k]} == {
            "track.m4a",
            ".usdb-media.sha256",
        }
        record = media_pair.verified_pair(folder / "track", b"settings")
        assert record and record.audio == folder / "track.m4a"


def test_library_results_are_marked_and_separate_from_the_summary(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("Bad", "New", "Old"):
        (tmp_path / f"{name}.txt").write_text(f"#MP3:{name}.mp3\n")
        (tmp_path / f"{name}.mp3").write_bytes(b"audio")
    (tmp_path / "Bad.mp3").unlink()
    with patch.object(library, "_normalize", side_effect=["-4.20 dB", None]):
        assert library.run(tmp_path, Console(True), normalize=True) == 1
    assert capsys.readouterr().out.splitlines() == [
        "Bad.txt",
        "  └─ ✗ Audio file is missing, empty or not a regular file",
        "Checking ReplayGain for New.txt",
        "New.txt",
        "  └─ ✓ ReplayGain tags written (-4.20 dB)",
        "Checking ReplayGain for Old.txt",
        "Old.txt",
        "  └─ ✓ ReplayGain already present",
        "",
        "Summary:",
        "  ✓ Passed: 2",
        "  Warnings: 0",
        "  ✗ Failed: 1",
        "",
        "Failed songs",
        "  ✗ Bad.txt — Audio file is missing, empty or not a regular file",
    ]


def test_instrumental_result_joins_the_tree_of_its_song(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "Song.txt").write_text("#MP3:a.mp3\n#INSTRUMENTAL:b.mp3\n")
    for name in ("a.mp3", "b.mp3"):
        (tmp_path / name).write_bytes(b"audio")
    with patch.object(
        library, "_normalize", side_effect=["-4.20 dB", replaygain.ReplayGainError]
    ):
        assert library.run(tmp_path, Console(True), normalize=True) == 1
    output = capsys.readouterr().out
    assert (
        "Song.txt\n"
        "  ├─ ✓ ReplayGain tags written (-4.20 dB)\n"
        "  └─ ✗ Instrumental: Could not add volume tags (ReplayGain)\n"
    ) in output
    assert _summary(output) == [
        "✓ Passed: 1",
        "Warnings: 0",
        "✗ Failed: 1",
        "",
        "Failed songs",
        "✗ Song.txt — Instrumental: Could not add volume tags (ReplayGain)",
    ]


def test_interrupt_still_shows_tracks_that_were_already_tagged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "Song.txt").write_text("#MP3:a.mp3\n#INSTRUMENTAL:b.mp3\n")
    for name in ("a.mp3", "b.mp3"):
        (tmp_path / name).write_bytes(b"audio")
    with (
        patch.object(
            library, "_normalize", side_effect=["-4.20 dB", KeyboardInterrupt]
        ),
        pytest.raises(KeyboardInterrupt),
    ):
        library.run(tmp_path, Console(True), normalize=True)
    assert "  └─ ✓ ReplayGain tags written (-4.20 dB)" in capsys.readouterr().out


def test_interrupt_summarizes_the_songs_checked_so_far(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for number in range(4):
        (tmp_path / f"{number}.txt").write_text(f"#MP3:{number}.mp3")
        (tmp_path / f"{number}.mp3").write_bytes(b"audio")
    with (
        patch.object(library, "_probe", side_effect=[False, True, KeyboardInterrupt]),
        patch.object(replaygain, "inspect"),
        pytest.raises(KeyboardInterrupt),
    ):
        library.run(tmp_path, Console(True))
    assert _summary(capsys.readouterr().out) == [
        "✓ Passed: 1",
        "Warnings: 0",
        "✗ Failed: 1",
        "Not processed: 2",
        "",
        "Failed songs",
        "✗ 0.txt — Unreadable or unsupported audio",
    ]


def test_folders_are_processed_in_alphabetical_order(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    names = [f"Song {number}" for number in range(10)]
    for name in reversed(names):
        (tmp_path / name).mkdir()
        (tmp_path / name / "song.txt").write_text("#MP3:missing.mp3")
    assert library.run(tmp_path, Console(True)) == 1
    lines = capsys.readouterr().out.splitlines()
    assert [line[:6] for line in lines if line.startswith("Song ")] == names


@pytest.mark.parametrize(
    ("kind", "message"),
    [
        ("missing", "Song library not found: "),
        ("file", "Song library must be a folder, not a file or link: "),
        ("link", "Song library must be a folder, not a file or link: "),
    ],
)
def test_unusable_library_names_the_folder_and_the_option(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    kind: str,
    message: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    root = Path("library")
    if kind == "file":
        root.touch()
    elif kind == "link":
        (tmp_path / "target").mkdir()
        try:
            root.symlink_to(tmp_path / "target")
        except OSError:
            pytest.skip("Symbolic links are unavailable")
    assert library.run(root, Console(True)) == 1
    assert capsys.readouterr().out.splitlines() == [
        "",
        f"✗ {message}library",
        "  Use -o to choose your song library.",
    ]
