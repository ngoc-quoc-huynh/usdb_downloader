from __future__ import annotations

import asyncio
import shutil
import subprocess
import threading
from contextlib import nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from mutagen.id3 import APIC, ID3, PictureType

from usdb_downloader import cover, media_pair, replaygain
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
        self.console.interactive = False
        self.console.print_song_step_spinner.return_value = nullcontext(
            self.console.print_song_step
        )

        self.extension = "mp3"

        def unchanged(
            path: Path, directory: Path, *, on_analyze: object
        ) -> tuple[Path, None]:
            return path, None

        self.stage = MagicMock(side_effect=unchanged)
        monkeypatch.setattr(replaygain, "stage", self.stage)

        async def audio(
            video_id: str,
            output_path: Path,
            info: object = None,
            on_progress: object = None,
        ) -> Path:
            path = Path(f"{output_path}.{self.extension}")
            path.write_bytes(b"audio-" + video_id.encode())
            return path

        async def video(
            video_id: str,
            output_path: Path,
            info: object = None,
            on_progress: object = None,
        ) -> None:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.with_name(output_path.name + ".mp4").write_bytes(
                b"video-" + video_id.encode()
            )

        self.extract = AsyncMock(return_value=({}, {}))
        monkeypatch.setattr(YoutubeDownloader, "extract_pair", self.extract)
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


def test_ambiguous_embedded_front_covers_are_ignored(tmp_path: Path) -> None:
    audio = tmp_path / "song.mp3"
    tags: Any = ID3()
    for desc in ("original", "remaster"):
        tags.add(APIC(type=PictureType.COVER_FRONT, desc=desc, data=desc.encode()))
    tags.save(audio)
    assert cover._embedded(audio) is None


@pytest.mark.asyncio
async def test_input_cover_is_copied_once_and_user_edits_win(song_run: SongRun) -> None:
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg is required")
    image = song_run.song.with_suffix(".jpg")
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=blue:s=16x16",
            "-frames:v",
            "1",
            str(image),
        ],
        check=True,
        timeout=10,
    )
    await song_run.run()
    assert song_run.cover_path.read_bytes() == image.read_bytes()
    song_run.cover_path.write_bytes(b"custom cover")
    with pytest.raises(FileExistsError):
        cover.save(song_run.cover_path, image.read_bytes())
    await song_run.run()
    assert song_run.cover_path.read_bytes() == b"custom cover"
    assert song_run.audio.await_count == 1
    song_run.console.print_search_cover.assert_not_called()


@pytest.mark.asyncio
async def test_invalid_cover_leaves_manual_search_available(song_run: SongRun) -> None:
    song_run.song.with_suffix(".jpg").write_bytes(b"\xff\xd8\xfftruncated")
    await song_run.run()
    assert not song_run.cover_path.exists()
    song_run.console.print_search_cover.assert_called_once()
    song_run.console.print_song_success.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("extension", ["m4a", "mp3"])
async def test_audio_extension_is_published_and_reused(
    song_run: SongRun, extension: str
) -> None:
    song_run.extension = extension
    song_run.song.write_text(
        "#AUDIO:old.wav\n#VIDEO:v=dQw4w9WgXcQ\n: 0 1 1 First\n", encoding="utf-8"
    )
    await song_run.run()
    await song_run.run()

    audio = Path(f"{song_run.base}.{extension}")
    assert audio.read_bytes() == b"audio-dQw4w9WgXcQ"
    headers = song_run.text_path.read_text(encoding="utf-8").splitlines()
    assert f"#MP3:{audio.name}" in headers
    assert f"#AUDIO:{audio.name}" in headers
    assert song_run.extract.await_count == 1
    assert song_run.audio.await_count == 1
    assert song_run.video.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("first,second", [("m4a", "mp3"), ("mp3", "m4a")])
async def test_changed_video_removes_previous_audio_extension(
    song_run: SongRun, first: str, second: str
) -> None:
    song_run.extension = first
    await song_run.run()
    song_run.write_song(video_id="eQw4w9WgXcQ")
    song_run.extension = second
    await song_run.run()

    assert not Path(f"{song_run.base}.{first}").exists()
    audio = Path(f"{song_run.base}.{second}")
    assert audio.read_bytes() == b"audio-eQw4w9WgXcQ"
    assert f"#MP3:{audio.name}" in song_run.text_path.read_text(encoding="utf-8")
    assert song_run.audio.await_count == 2
    assert song_run.video.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy", [False, True])
async def test_switch_preserves_unverified_audio(
    song_run: SongRun, legacy: bool
) -> None:
    await song_run.run()
    if legacy:
        (song_run.directory / ".usdb-media.sha256").write_bytes(b"0" * 64)
    else:
        song_run.audio_path.write_bytes(b"custom track")
    previous = song_run.audio_path.read_bytes()
    song_run.extension = "m4a"
    await song_run.run()
    assert song_run.audio_path.read_bytes() == previous
    assert song_run.base.with_suffix(".m4a").is_file()
    assert "#MP3:Artist - Song.m4a" in song_run.text_path.read_text(encoding="utf-8")


@pytest.mark.asyncio
@pytest.mark.parametrize("damage", ["missing", "empty", "symlink", "unreadable"])
async def test_switch_skips_invalid_old_track(
    song_run: SongRun, damage: str, monkeypatch: MonkeyPatch
) -> None:
    await song_run.run()
    old = song_run.audio_path
    original = old.read_bytes()
    if damage == "missing":
        old.unlink()
    elif damage == "empty":
        old.write_bytes(b"")
    elif damage == "symlink":
        target = old.rename(old.with_suffix(".original"))
        old.symlink_to(target)
    else:
        digest = media_pair._digest

        def deny_old(path: Path) -> str:
            if path == old:
                raise PermissionError
            return digest(path)

        monkeypatch.setattr(media_pair, "_digest", deny_old)

    song_run.extension = "m4a"
    await song_run.run()
    assert song_run.base.with_suffix(".m4a").is_file()
    assert old.is_symlink() == (damage == "symlink")
    if damage == "missing":
        assert not old.exists()
    else:
        assert old.read_bytes() == (b"" if damage == "empty" else original)


@pytest.mark.asyncio
async def test_text_publication_failure_restores_previous_outputs(
    song_run: SongRun, monkeypatch: MonkeyPatch
) -> None:
    song_run.extension = "m4a"
    await song_run.run()
    song_run.cover_path.write_bytes(b"cover")
    before = {p.name: p.read_bytes() for p in song_run.directory.iterdir()}
    song_run.write_song(video_id="eQw4w9WgXcQ", lyric="Updated")
    song_run.extension = "mp3"
    replace = Path.replace
    failed = False

    def fail_once(source: Path, target: Path) -> Path:
        nonlocal failed
        if not failed and target == song_run.text_path:
            failed = True
            raise OSError("Simulated text publication failure")
        return replace(source, target)

    monkeypatch.setattr(Path, "replace", fail_once)
    await song_run.run()

    assert failed
    assert {p.name: p.read_bytes() for p in song_run.directory.iterdir()} == before
    song_run.console.print_summary.assert_called_with(
        processed=0,
        skipped=[],
        failures=[(song_run.song.name, "Could not save song files")],
    )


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
async def test_audio_is_tagged_while_video_is_still_running(song_run: SongRun) -> None:
    tagged = asyncio.Event()
    loop = asyncio.get_running_loop()

    def stage(audio: Path, directory: Path, **kwargs: object) -> tuple[Path, str]:
        loop.call_soon_threadsafe(tagged.set)
        return audio, "-3.00 dB"

    async def video(output_path: Path, **kwargs: object) -> None:
        await asyncio.wait_for(tagged.wait(), timeout=3)
        assert not song_run.audio_path.exists()
        output_path.with_suffix(".mp4").write_bytes(b"video")

    song_run.video.side_effect = video
    song_run.stage.side_effect = stage
    await song_run.run()
    assert song_run.audio_path.is_file()
    song_run.stage.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["tagging", "record", "audio", "cancel"])
async def test_failed_tag_update_keeps_verified_pair(
    song_run: SongRun, monkeypatch: MonkeyPatch, failure: str
) -> None:
    await song_run.run()
    before = {p.name: p.read_bytes() for p in song_run.directory.iterdir()}
    song_run.write_song(lyric="Updated")
    started = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()

    def stage(audio: Path, directory: Path, *, on_analyze: object) -> tuple[Path, str]:
        staged = directory / audio.name
        staged.write_bytes(b"partial edit")
        if failure == "tagging":
            raise replaygain.ReplayGainError
        if failure == "cancel":
            loop.call_soon_threadsafe(started.set)
            assert release.wait(timeout=5)
        return staged, "-4.20 dB"

    song_run.stage.side_effect = stage
    replace = Path.replace

    def fail_replace(source: Path, target: Path) -> Path:
        if target == failed_target and not source.parent.name.startswith(".previous-"):
            raise OSError("Simulated publication failure")
        return replace(source, target)

    if failure in ("record", "audio"):
        failed_target = (
            song_run.audio_path
            if failure == "audio"
            else song_run.directory / ".usdb-media.sha256"
        )
        monkeypatch.setattr(Path, "replace", fail_replace)
    if failure == "cancel":
        task = asyncio.create_task(song_run.run())
        try:
            await asyncio.wait_for(started.wait(), timeout=2)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        await song_run.run()
        song_run.console.print_song_error.assert_called_once()
    assert {p.name: p.read_bytes() for p in song_run.directory.iterdir()} == before
    assert song_run.extract.await_count == 1
    assert all(
        "ReplayGain tags written" not in step.args[0]
        for step in song_run.console.print_song_step.call_args_list
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("after_commit", [False, True])
async def test_interrupt_during_offline_rename_keeps_cache_consistent(
    song_run: SongRun, monkeypatch: MonkeyPatch, after_commit: bool
) -> None:
    await song_run.run()
    audio = song_run.audio_path
    old = media_pair.offline_record(audio)
    assert old is not None
    staged = song_run.input / audio.name
    staged.write_bytes(b"tagged")
    replace = Path.replace

    def interrupt(source: Path, target: Path) -> Path:
        result = replace(source, target)
        if source == (staged if after_commit else audio.parent / ".usdb-media.sha256"):
            raise KeyboardInterrupt
        return result

    monkeypatch.setattr(Path, "replace", interrupt)
    with pytest.raises(KeyboardInterrupt):
        media_pair.publish_update(old, staged)
    assert media_pair.offline_record(audio) is not None
    assert (audio.read_bytes() == b"tagged") == after_commit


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
@pytest.mark.parametrize("failure", ["extraction", "video"])
async def test_partial_failure_preserves_previous_song(
    song_run: SongRun, failure: str
) -> None:
    await song_run.run()
    song_run.cover_path.write_bytes(b"existing cover")
    old_text = song_run.text_path.read_bytes()
    song_run.write_song(video_id="eQw4w9WgXcQ", lyric="Updated")
    step = song_run.extract if failure == "extraction" else song_run.video
    step.side_effect = YoutubeDownloaderException("Download failed")
    await song_run.run()

    assert song_run.audio_path.read_bytes() == b"audio-dQw4w9WgXcQ"
    assert song_run.video_path.read_bytes() == b"video-dQw4w9WgXcQ"
    assert song_run.text_path.read_bytes() == old_text
    assert song_run.cover_path.read_bytes() == b"existing cover"
    record = media_pair.verified_pair(
        song_run.base, YoutubeDownloader.media_settings("dQw4w9WgXcQ")
    )
    assert record and record.audio == song_run.audio_path
    assert song_run.console.print_search_cover.call_count == 1
    song_run.console.print_summary.assert_called_with(
        processed=0,
        skipped=[],
        failures=[(song_run.song.name, "Media download failed")],
    )


@pytest.mark.asyncio
async def test_first_failure_publishes_no_song(song_run: SongRun) -> None:
    song_run.video.side_effect = YoutubeDownloaderException("Video failed")
    await song_run.run()

    assert not song_run.audio_path.exists()
    assert not song_run.video_path.exists()
    assert not song_run.text_path.exists()
    song_run.console.print_search_cover.assert_not_called()
    song_run.console.print_summary.assert_called_with(
        processed=0,
        skipped=[],
        failures=[(song_run.song.name, "Media download failed")],
    )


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
    song_run.console.print_summary.assert_called_with(
        processed=0,
        skipped=[],
        failures=[(song_run.song.name, "Could not save song files")],
    )
