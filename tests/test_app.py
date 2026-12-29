from __future__ import annotations

import asyncio
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import ANY, AsyncMock, MagicMock, call

import pytest

from usdb_downloader import replaygain, updates
from usdb_downloader.app import App
from usdb_downloader.console import Console
from usdb_downloader.parser import File
from usdb_downloader.youtube_downloader import YoutubeDownloaderException

if TYPE_CHECKING:
    from usdb_downloader.progress import ProgressCallback


def mock_songs(app: App, files: list[File]) -> None:
    sources = {Path(f"{file.name}.txt"): file for file in files}
    app._parser.iter_sources = MagicMock(return_value=iter(sources))
    app._parser.read_song = MagicMock(side_effect=sources.__getitem__)


async def write_audio(
    *,
    video_id: str,
    output_path: Path,
    info: object = None,
    on_progress: ProgressCallback | None = None,
) -> Path:
    if on_progress:
        on_progress("audio", "downloading", 50, None, None)
    audio = output_path.parent / f"{output_path.name}.mp3"
    audio.write_bytes(b"audio")
    if on_progress:
        on_progress("audio", "finished", 100, None, None)
    return audio


async def write_video(
    *, video_id: str, output_path: Path, info: object = None, on_progress: object = None
) -> None:
    (output_path.parent / f"{output_path.name}.mp4").write_bytes(b"video")


@pytest.fixture
def input_dir(tmp_path: Path) -> Path:
    return tmp_path / "input"


@pytest.fixture
def output_dir(tmp_path: Path) -> Path:
    return tmp_path / "output"


@pytest.fixture
def mock_console() -> MagicMock:
    console = MagicMock()
    console.interactive = False

    @contextmanager
    def spinner_ctx(message: str):
        yield console.print_song_step

    console.print_song_step_spinner.side_effect = spinner_ctx

    @contextmanager
    def progress_ctx(video_id: str):
        yield console.progress_callback

    console.download_progress.side_effect = progress_ctx
    return console


@pytest.fixture
def app(
    input_dir: Path,
    output_dir: Path,
    mock_console: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> App:
    # These download doubles produce placeholder bytes, not encoded audio.
    def unchanged(
        audio: Path, directory: Path, *, on_analyze: object
    ) -> tuple[Path, None]:
        return audio, None

    monkeypatch.setattr(replaygain, "stage", unchanged)
    instance = App(input_dir=input_dir, output_dir=output_dir, console=mock_console)
    instance._youtube_downloader.extract_pair = AsyncMock(return_value=({}, {}))
    return instance


@pytest.fixture
def sample_file() -> File:
    return File(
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


@pytest.mark.asyncio
async def test_verbose_download_logs_replaygain_failure(
    app: App,
    sample_file: File,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_songs(app, [sample_file])
    app._console = Console(enabled=False)
    monkeypatch.setattr(updates, "available", MagicMock(return_value=None))
    app._youtube_downloader.download_audio = AsyncMock(side_effect=write_audio)
    app._youtube_downloader.download_video = AsyncMock(side_effect=write_video)
    monkeypatch.setattr(
        replaygain, "stage", MagicMock(side_effect=replaygain.ReplayGainError)
    )
    await app.run()
    assert sample_file.name in caplog.text
    assert "Could not measure or tag audio for ReplayGain" in caplog.text


@pytest.mark.asyncio
async def test_song_missing_after_scan_fails_before_extraction(
    app: App, input_dir: Path, mock_console: MagicMock
) -> None:
    source = input_dir / "Missing.txt"
    app._parser.iter_sources = MagicMock(return_value=iter([source]))
    await app.run()
    assert isinstance(app._youtube_downloader.extract_pair, AsyncMock)
    app._youtube_downloader.extract_pair.assert_not_awaited()
    mock_console.print_song_error.assert_called_once_with(
        "Missing.txt — Input file no longer exists"
    )
    mock_console.print_summary.assert_called_once_with(
        processed=0,
        skipped=[],
        failures=[("Missing.txt", "Input file no longer exists")],
    )


@pytest.mark.asyncio
async def test_run_with_no_files(
    app: App,
    mock_console: MagicMock,
) -> None:
    mock_songs(app, [])

    await app.run()

    mock_console.print_song_count.assert_called_once_with(0)
    mock_console.print_summary.assert_not_called()


@pytest.mark.asyncio
async def test_shared_video_warns_but_processes_both_songs(
    app: App, input_dir: Path, mock_console: MagicMock
) -> None:
    input_dir.mkdir()
    for name in ("Solo.txt", "Duet.txt"):
        (input_dir / name).write_text("#VIDEO:v=dQw4w9WgXcQ\n")
    app._youtube_downloader.download_audio = AsyncMock(side_effect=write_audio)
    app._youtube_downloader.download_video = AsyncMock(side_effect=write_video)
    await app.run()
    mock_console.library_issue.assert_called_once()
    assert mock_console.library_issue.call_args.kwargs["warning"] is True
    name, reason = mock_console.library_issue.call_args.args
    assert "dQw4w9WgXcQ" in reason
    assert {name, reason.split()[-1]} == {"Solo.txt", "Duet.txt"}
    mock_console.print_summary.assert_called_once_with(
        processed=2, failures=[], skipped=[]
    )


@pytest.mark.asyncio
async def test_invalid_ids_are_reported_separately(
    app: App, input_dir: Path, mock_console: MagicMock
) -> None:
    input_dir.mkdir()
    (input_dir / "Bad.txt").write_text("#VIDEO:v=bad\n")
    (input_dir / "Missing.txt").write_text("#TITLE:Missing\n")
    await app.run()
    mock_console.print_song_count.assert_called_once_with(0)
    mock_console.print_song_error.assert_not_called()
    assert sorted(mock_console.print_summary.call_args.kwargs["skipped"]) == [
        "Bad.txt",
        "Missing.txt",
    ]


@pytest.mark.asyncio
async def test_run_reports_unreadable_file_and_processes_valid_song(
    app: App,
    input_dir: Path,
    mock_console: MagicMock,
) -> None:
    input_dir.mkdir()
    (input_dir / "[bold]Unreadable.txt").write_bytes(b"\xff")
    (input_dir / "Valid.txt").write_text(
        "#VIDEO:v=dQw4w9WgXcQ\n",
        encoding="utf-8",
    )
    app._youtube_downloader.download_audio = AsyncMock(side_effect=write_audio)
    app._youtube_downloader.download_video = AsyncMock(side_effect=write_video)

    await app.run()

    mock_console.print_song_count.assert_called_once_with(1)
    mock_console.print_song_error.assert_called_once_with(
        "[bold]Unreadable.txt — Invalid UTF-8 text"
    )
    mock_console.print_song_success.assert_called_once()
    mock_console.print_summary.assert_called_once_with(
        processed=1,
        skipped=[],
        failures=[("[bold]Unreadable.txt", "Invalid UTF-8 text")],
    )


@pytest.mark.asyncio
async def test_run_summarizes_unreadable_file_when_all_inputs_fail(
    app: App,
    input_dir: Path,
    mock_console: MagicMock,
) -> None:
    input_dir.mkdir()
    (input_dir / "Unreadable.txt").write_bytes(b"\xff")

    await app.run()

    mock_console.print_song_count.assert_called_once_with(0)
    mock_console.print_song_error.assert_called_once_with(
        "Unreadable.txt — Invalid UTF-8 text"
    )
    mock_console.print_summary.assert_called_once_with(
        processed=0, skipped=[], failures=[("Unreadable.txt", "Invalid UTF-8 text")]
    )


@pytest.mark.asyncio
async def test_update_notice_once_for_new_downloads_only(
    app: App, mock_console: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = updates.Release("v2.10.0")
    check = MagicMock(return_value=release)
    monkeypatch.setattr(updates, "available", check)
    mock_console.interactive = True
    app._youtube_downloader.download_audio = AsyncMock(side_effect=write_audio)
    app._youtube_downloader.download_video = AsyncMock(side_effect=write_video)
    files = [File(name=str(i), video_id=f"{i:011}") for i in range(2)]
    mock_songs(app, files)
    assert await app.run() == release
    mock_songs(app, files)
    assert await app.run() is None
    check.assert_called_once()


@pytest.mark.asyncio
async def test_run_with_single_file_success(
    app: App,
    mock_console: MagicMock,
    sample_file: File,
    output_dir: Path,
) -> None:
    mock_songs(app, [sample_file])
    app._youtube_downloader.download_audio = AsyncMock(side_effect=write_audio)
    app._youtube_downloader.download_video = AsyncMock(side_effect=write_video)
    download_pair = AsyncMock(wraps=app._youtube_downloader.download_pair)
    app._youtube_downloader.download_pair = download_pair

    await app.run()

    mock_console.print_song_count.assert_called_once_with(1)
    mock_console.print_song_start.assert_called_once_with(
        idx=1,
        total=1,
        name="Test - My Song",
    )
    text = output_dir / sample_file.name / f"{sample_file.name}.txt"
    assert f"#MP3:{sample_file.name}.mp3" in text.read_text(encoding="utf-8")
    mock_console.print_song_step.assert_any_call("Parsed song file")

    audio_path = app._youtube_downloader.download_audio.call_args.kwargs["output_path"]
    video_path = app._youtube_downloader.download_video.call_args.kwargs["output_path"]
    song_dir = output_dir / "Test - My Song"
    assert audio_path == video_path
    assert audio_path.name == "Test - My Song"
    assert audio_path.parent != song_dir
    assert audio_path.parent.parent == song_dir
    assert (song_dir / "Test - My Song.mp3").read_bytes() == b"audio"
    assert (song_dir / "Test - My Song.mp4").read_bytes() == b"video"
    app._youtube_downloader.download_audio.assert_called_once_with(
        video_id="dQw4w9WgXcQ",
        output_path=audio_path,
        info={},
        on_progress=ANY,
    )
    app._youtube_downloader.download_video.assert_called_once_with(
        video_id="dQw4w9WgXcQ",
        output_path=audio_path,
        info={},
        on_progress=mock_console.progress_callback,
    )

    mock_console.download_progress.assert_called_once_with("dQw4w9WgXcQ")
    assert download_pair.await_args is not None
    assert (
        download_pair.await_args.kwargs["on_progress"] is mock_console.progress_callback
    )
    mock_console.print_song_step_spinner.assert_called_once_with("Saving song files")
    assert [
        event
        for event in mock_console.progress_callback.call_args_list
        if event.args[0] == "audio"
    ] == [
        call("audio", "preparing", None, None, None),
        call("audio", "downloading", 50, None, None),
        call("audio", "Checking ReplayGain", None, None, None),
        call("audio", "finished", 100.0, None, None),
    ]
    mock_console.print_song_step.assert_any_call("ReplayGain already present")

    mock_console.print_song_success.assert_called_once()
    mock_console.print_search_cover.assert_called_once_with(
        name="Test - My Song",
        url="https://www.google.com/search?tbm=isch&q=Test%20-%20My%20Song%20Spotify%20Cover",
    )
    mock_console.print_summary.assert_called_once_with(
        processed=1,
        failures=[],
        skipped=[],
    )


@pytest.mark.asyncio
async def test_run_uses_returned_audio_path(
    app: App, sample_file: File, output_dir: Path
) -> None:
    mock_songs(app, [sample_file])

    async def download_audio(
        *,
        video_id: str,
        output_path: Path,
        info: object = None,
        on_progress: object = None,
    ) -> Path:
        output_path.with_suffix(".m4a").write_bytes(b"unused")
        return await write_audio(video_id=video_id, output_path=output_path)

    app._youtube_downloader.download_audio = AsyncMock(side_effect=download_audio)
    app._youtube_downloader.download_video = AsyncMock(side_effect=write_video)

    await app.run()

    song_dir = output_dir / sample_file.name
    assert (song_dir / f"{sample_file.name}.mp3").read_bytes() == b"audio"
    assert not (song_dir / f"{sample_file.name}.m4a").exists()


@pytest.mark.asyncio
async def test_run_with_youtube_downloader_exception(
    app: App,
    mock_console: MagicMock,
    sample_file: File,
) -> None:
    mock_songs(app, [sample_file])
    app._youtube_downloader.download_audio = AsyncMock(
        side_effect=YoutubeDownloaderException(
            "https://example.invalid/?token=private",
            reason="Audio download failed (HTTP 403)",
        )
    )
    app._youtube_downloader.download_video = AsyncMock()

    await app.run()

    mock_console.print_song_count.assert_called_once_with(1)
    mock_console.print_song_error.assert_called_once_with(
        "Test - My Song.txt — Audio download failed (HTTP 403)"
    )
    mock_console.print_song_success.assert_not_called()
    mock_console.print_search_cover.assert_not_called()
    mock_console.print_summary.assert_called_once_with(
        processed=0,
        skipped=[],
        failures=[("Test - My Song.txt", "Audio download failed (HTTP 403)")],
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("failed_download", ["audio", "video"])
async def test_run_waits_for_sibling_download_after_failure(
    app: App,
    mock_console: MagicMock,
    sample_file: File,
    failed_download: str,
) -> None:
    second_file = File(
        name="Test - Your Song",
        video_id="eQw4w9WgXcQ",
        headers={},
        lyrics=[],
    )
    mock_songs(app, [sample_file, second_file])

    release_sibling = asyncio.Event()
    sibling_started = asyncio.Event()
    sibling_finished = asyncio.Event()
    second_song_started = asyncio.Event()

    def track_song_start(*, idx: int, total: int, name: str) -> None:
        if idx == 2:
            second_song_started.set()

    mock_console.print_song_start.side_effect = track_song_start

    async def download_audio(
        video_id: str,
        output_path: Path,
        info: object = None,
        on_progress: object = None,
    ) -> Path:
        if video_id == sample_file.video_id:
            if failed_download == "audio":
                raise YoutubeDownloaderException("Audio failed")
            sibling_started.set()
            await release_sibling.wait()
            sibling_finished.set()
        return await write_audio(video_id=video_id, output_path=output_path)

    async def download_video(
        video_id: str,
        output_path: Path,
        info: object = None,
        on_progress: object = None,
    ) -> None:
        if video_id == sample_file.video_id:
            if failed_download == "video":
                raise YoutubeDownloaderException("Video failed")
            sibling_started.set()
            await release_sibling.wait()
            sibling_finished.set()
        else:
            await write_video(video_id=video_id, output_path=output_path)

    app._youtube_downloader.download_audio = download_audio
    app._youtube_downloader.download_video = download_video

    run_task = asyncio.create_task(app.run())
    try:
        await asyncio.wait_for(sibling_started.wait(), timeout=1)
        checkpoint = asyncio.Event()
        asyncio.get_running_loop().call_soon(checkpoint.set)
        await checkpoint.wait()

        assert not second_song_started.is_set()
        assert not mock_console.print_summary.called
        assert not run_task.done()
    finally:
        release_sibling.set()
        await run_task

    assert sibling_finished.is_set()
    assert second_song_started.is_set()
    assert (
        mock_console.progress_callback.call_args_list.count(
            call("audio", "Checking ReplayGain", None, None, None)
        )
        == 1
    )
    mock_console.print_summary.assert_called_once_with(
        processed=1,
        skipped=[],
        failures=[("Test - My Song.txt", "Media download failed")],
    )


@pytest.mark.asyncio
async def test_run_propagates_unexpected_error_after_sibling_finishes(
    app: App,
    sample_file: File,
) -> None:
    mock_songs(app, [sample_file])
    release_sibling = asyncio.Event()
    sibling_started = asyncio.Event()
    sibling_finished = asyncio.Event()

    async def download_audio(
        video_id: str,
        output_path: Path,
        info: object = None,
        on_progress: object = None,
    ) -> Path:
        raise RuntimeError("Unexpected download error")

    async def download_video(
        video_id: str,
        output_path: Path,
        info: object = None,
        on_progress: object = None,
    ) -> None:
        sibling_started.set()
        await release_sibling.wait()
        sibling_finished.set()

    app._youtube_downloader.download_audio = download_audio
    app._youtube_downloader.download_video = download_video

    run_task = asyncio.create_task(app.run())
    try:
        await asyncio.wait_for(sibling_started.wait(), timeout=1)
        checkpoint = asyncio.Event()
        asyncio.get_running_loop().call_soon(checkpoint.set)
        await checkpoint.wait()
        assert not run_task.done()
    finally:
        release_sibling.set()

    try:
        await run_task
    except RuntimeError as error:
        assert str(error) == "Unexpected download error"
    else:
        raise AssertionError("Unexpected download errors must propagate")

    assert sibling_finished.is_set()


@pytest.mark.asyncio
async def test_each_song_is_published_before_reading_the_next(
    app: App, output_dir: Path, mock_console: MagicMock
) -> None:
    files = [File(name=str(i), video_id=f"{i:011}") for i in range(3)]
    mock_songs(app, files)
    started: list[str] = []

    async def video(
        video_id: str,
        output_path: Path,
        info: object = None,
        on_progress: object = None,
    ) -> None:
        idx = len(started)
        started.append(video_id)
        assert isinstance(app._parser.read_song, MagicMock)
        assert app._parser.read_song.call_count == idx + 1
        assert mock_console.print_song_start.call_count == idx + 1
        if idx:
            previous = files[idx - 1].name
            assert (output_dir / previous / f"{previous}.mp4").is_file()
            assert (output_dir / previous / ".usdb-media.sha256").is_file()
        await write_video(video_id=video_id, output_path=output_path)

    app._youtube_downloader.download_audio = AsyncMock(side_effect=write_audio)
    app._youtube_downloader.download_video = video
    await app.run()

    assert started == [file.video_id for file in files]
    for file in files:
        assert (output_dir / file.name / f"{file.name}.mp4").is_file()
    mock_console.print_summary.assert_called_once_with(
        processed=3, failures=[], skipped=[]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("cancellations", [1, 3])
async def test_cancel_drains_both_streams_before_cleaning_staging(
    app: App, output_dir: Path, cancellations: int
) -> None:
    files = [File(name=str(i), video_id=f"{i:011}") for i in range(2)]
    mock_songs(app, files)
    started = asyncio.Event()
    release = asyncio.Event()
    paths: list[Path] = []
    finished: list[str] = []

    async def stream(
        video_id: str,
        output_path: Path,
        info: object = None,
        on_progress: object = None,
    ) -> Path:
        assert video_id == files[0].video_id
        paths.append(output_path.parent)
        if len(paths) == 2:
            started.set()
        await release.wait()
        assert output_path.parent.is_dir()
        finished.append(video_id)
        return output_path

    app._youtube_downloader.download_audio = AsyncMock(side_effect=stream)
    app._youtube_downloader.download_video = AsyncMock(side_effect=stream)
    run = asyncio.create_task(app.run())
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        for _ in range(cancellations):
            run.cancel()
            await asyncio.sleep(0)
        assert not run.done()
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await run
    assert len(finished) == 2
    assert all(not path.exists() for path in paths)
    assert not list(output_dir.rglob("*.mp4"))
    assert not (output_dir / files[1].name).exists()


@pytest.mark.asyncio
async def test_run_with_multiple_files_mixed_results(
    app: App,
    mock_console: MagicMock,
    output_dir: Path,
) -> None:
    file1 = File(
        name="Test - My Song",
        video_id="dQw4w9WgXcQ",
        headers={
            "ARTIST": "Test",
            "COVER": "Test - My Song.jpg",
            "MP3": "Test - My Song.mp3",
            "TITLE": "My Song",
            "VIDEO": "Test - My Song.mp4",
        },
        lyrics=[": 0 1 2 My"],
    )
    file2 = File(
        name="Test - Your Song",
        video_id="eQw4w9WgXcQ",
        headers={
            "ARTIST": "Test",
            "COVER": "Test - Your Song.jpg",
            "MP3": "Test - Your Song.mp3",
            "TITLE": "Your Song",
            "VIDEO": "Test - Your Song.mp4",
        },
        lyrics=[": 0 1 2 Two"],
    )
    file3 = File(
        name="Test - Our Song",
        video_id="fQw4w9WgXcQ",
        headers={
            "ARTIST": "Test",
            "COVER": "Test - Our Song.jpg",
            "MP3": "Test - Our Song.mp3",
            "TITLE": "Our Song",
            "VIDEO": "Test - Our Song.mp4",
        },
        lyrics=[": 0 1 2 Three"],
    )

    mock_songs(app, [file1, file2, file3])

    async def download_audio(
        *,
        video_id: str,
        output_path: Path,
        info: object = None,
        on_progress: object = None,
    ) -> Path:
        if video_id == file2.video_id:
            raise YoutubeDownloaderException("Download failed")
        return await write_audio(video_id=video_id, output_path=output_path)

    app._youtube_downloader.download_audio = AsyncMock(side_effect=download_audio)
    app._youtube_downloader.download_video = AsyncMock(side_effect=write_video)

    await app.run()

    mock_console.print_song_count.assert_called_once_with(3)
    assert mock_console.print_song_start.call_count == 3
    mock_console.print_song_start.assert_any_call(
        idx=1,
        total=3,
        name="Test - My Song",
    )
    mock_console.print_song_start.assert_any_call(
        idx=2,
        total=3,
        name="Test - Your Song",
    )
    mock_console.print_song_start.assert_any_call(
        idx=3,
        total=3,
        name="Test - Our Song",
    )

    assert mock_console.print_song_success.call_count == 2
    assert mock_console.print_search_cover.call_count == 2
    assert mock_console.print_song_error.call_count == 1
    mock_console.print_summary.assert_called_once_with(
        processed=2,
        skipped=[],
        failures=[("Test - Your Song.txt", "Media download failed")],
    )


@pytest.mark.asyncio
async def test_song_processing_does_not_race_aliases(app: App) -> None:
    files = [File(name=name, video_id="dQw4w9WgXcQ") for name in ("Song", "SONG")]
    mock_songs(app, files)
    app._youtube_downloader.download_audio = AsyncMock(side_effect=write_audio)

    async def video(
        video_id: str,
        output_path: Path,
        info: object = None,
        on_progress: object = None,
    ) -> None:
        if output_path.name == "Song":
            assert isinstance(app._parser.read_song, MagicMock)
            assert app._parser.read_song.call_count == 1
        await write_video(video_id=video_id, output_path=output_path)

    app._youtube_downloader.download_video = video
    await app.run()
    assert isinstance(app._parser.read_song, MagicMock)
    assert app._parser.read_song.call_count == 2
