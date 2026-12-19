from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import pytest

from usdb_downloader.app import App
from usdb_downloader.youtube_downloader import (
    YoutubeDownloader,
    YoutubeDownloaderException,
)

if TYPE_CHECKING:
    from pytest import MonkeyPatch


class SongRun:
    def __init__(self, root: Path, monkeypatch: MonkeyPatch) -> None:
        self.input = root / "input"
        self.output = root / "output"
        self.input.mkdir()
        self.song = self.input / "Artist - Song.txt"
        self.directory = self.output / "Artist - Song"
        self.base = self.directory / "Artist - Song"
        self.audio_path = self.base.with_suffix(".mp3")
        self.video_path = self.base.with_suffix(".mp4")
        self.text_path = self.base.with_suffix(".txt")
        self.cover_path = self.base.with_suffix(".jpg")
        self.console = MagicMock()
        self.console.print_song_step_spinner.return_value = nullcontext()

        async def audio(video_id: str, output_path: Path) -> None:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.with_name(output_path.name + ".mp3").write_bytes(
                b"audio-" + video_id.encode()
            )

        async def video(video_id: str, output_path: Path) -> None:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.with_name(output_path.name + ".mp4").write_bytes(
                b"video-" + video_id.encode()
            )

        self.audio = AsyncMock(side_effect=audio)
        self.video = AsyncMock(side_effect=video)
        monkeypatch.setattr(YoutubeDownloader, "download_audio", self.audio)
        monkeypatch.setattr(YoutubeDownloader, "download_video", self.video)
        self.write_song()

    def write_song(self, video_id: str = "dQw4w9WgXcQ", lyric: str = "First") -> None:
        self.song.write_text(
            f"#VIDEO:v={video_id}\n: 0 1 1 {lyric}\n", encoding="utf-8"
        )

    async def run(self) -> None:
        await App(self.input, self.output, self.console).run()


@pytest.fixture
def song_run(tmp_path: Path, monkeypatch: MonkeyPatch) -> SongRun:
    return SongRun(tmp_path, monkeypatch)


@pytest.mark.asyncio
async def test_reuses_media_when_only_lyrics_change(song_run: SongRun) -> None:
    await song_run.run()
    song_run.write_song(lyric="Updated")
    await song_run.run()

    assert song_run.audio.await_count == 1
    assert song_run.video.await_count == 1
    assert song_run.audio_path.read_bytes() == b"audio-dQw4w9WgXcQ"
    assert song_run.video_path.read_bytes() == b"video-dQw4w9WgXcQ"
    assert ": 0 1 1 Updated" in song_run.text_path.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_changed_video_id_downloads_new_pair(song_run: SongRun) -> None:
    await song_run.run()
    song_run.write_song(video_id="eQw4w9WgXcQ")
    await song_run.run()

    assert song_run.audio.await_count == 2
    assert song_run.video.await_count == 2
    assert song_run.audio_path.read_bytes() == b"audio-eQw4w9WgXcQ"
    assert song_run.video_path.read_bytes() == b"video-eQw4w9WgXcQ"


@pytest.mark.asyncio
async def test_changed_encoding_downloads_new_pair(
    song_run: SongRun, monkeypatch: MonkeyPatch
) -> None:
    await song_run.run()
    monkeypatch.setattr(
        YoutubeDownloader,
        "_DEFAULT_VIDEO_OPTS",
        {**YoutubeDownloader._DEFAULT_VIDEO_OPTS, "format": "different-format"},
    )
    await song_run.run()

    assert song_run.audio.await_count == 2
    assert song_run.video.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("damage", ["missing", "same-size", "no-record", "empty"])
async def test_damaged_media_downloads_new_pair(song_run: SongRun, damage: str) -> None:
    await song_run.run()
    if damage == "missing":
        song_run.video_path.unlink()
    elif damage == "no-record":
        (song_run.directory / ".usdb-media.sha256").unlink()
    elif damage == "empty":
        song_run.audio_path.write_bytes(b"")
    else:
        original = song_run.video_path.read_bytes()
        song_run.video_path.write_bytes(b"x" * len(original))
    await song_run.run()

    assert song_run.audio.await_count == 2
    assert song_run.video.await_count == 2
    assert song_run.video_path.read_bytes() == b"video-dQw4w9WgXcQ"
    assert song_run.audio_path.read_bytes() == b"audio-dQw4w9WgXcQ"


@pytest.mark.asyncio
async def test_partial_failure_preserves_previous_song(song_run: SongRun) -> None:
    await song_run.run()
    song_run.cover_path.write_bytes(b"existing cover")
    old_text = song_run.text_path.read_bytes()
    song_run.write_song(video_id="eQw4w9WgXcQ", lyric="Updated")
    song_run.video.side_effect = YoutubeDownloaderException("Video failed")
    await song_run.run()

    assert song_run.audio_path.read_bytes() == b"audio-dQw4w9WgXcQ"
    assert song_run.video_path.read_bytes() == b"video-dQw4w9WgXcQ"
    assert song_run.text_path.read_bytes() == old_text
    assert song_run.cover_path.read_bytes() == b"existing cover"
    assert song_run.console.print_search_cover.call_count == 1
    song_run.console.print_summary.assert_called_with(processed=0, failed=1)


@pytest.mark.asyncio
async def test_first_failure_publishes_no_song(song_run: SongRun) -> None:
    song_run.video.side_effect = YoutubeDownloaderException("Video failed")
    await song_run.run()

    assert not song_run.audio_path.exists()
    assert not song_run.video_path.exists()
    assert not song_run.text_path.exists()
    song_run.console.print_search_cover.assert_not_called()
    song_run.console.print_summary.assert_called_with(processed=0, failed=1)


@pytest.mark.asyncio
@pytest.mark.parametrize("filename", ["Artist - Song.mp4", ".usdb-media.sha256"])
async def test_publish_failure_restores_old_pair(
    song_run: SongRun, monkeypatch: MonkeyPatch, filename: str
) -> None:
    await song_run.run()
    before = {p.name: p.read_bytes() for p in song_run.directory.iterdir()}
    song_run.write_song(video_id="eQw4w9WgXcQ")
    replace = Path.replace
    failed = False

    def fail_once(source: Path, target: Path) -> Path:
        nonlocal failed
        if not failed and target == song_run.directory / filename:
            failed = True
            raise OSError("Simulated replacement failure")
        return replace(source, target)

    monkeypatch.setattr(Path, "replace", fail_once)
    await song_run.run()

    assert failed
    assert {p.name: p.read_bytes() for p in song_run.directory.iterdir()} == before
    song_run.console.print_summary.assert_called_with(processed=0, failed=1)
