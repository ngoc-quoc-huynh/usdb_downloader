from __future__ import annotations

import asyncio
import errno
import logging
import urllib.parse
from pathlib import Path
from typing import TYPE_CHECKING

from usdb_downloader import cover, media_pair, replaygain, updates
from usdb_downloader.parser import Parser, SongInputError, SongReadError
from usdb_downloader.staging import staging_directory
from usdb_downloader.youtube_downloader import (
    YoutubeDownloader,
    YoutubeDownloaderException,
)

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from usdb_downloader.console import Console

logger = logging.getLogger(__name__)


class App:
    def __init__(
        self,
        input_dir: Path,
        output_dir: Path,
        console: Console,
    ) -> None:
        self._output_dir = output_dir
        self._console = console
        self._parser = Parser(input_dir=input_dir, output_dir=output_dir)
        self._youtube_downloader = YoutubeDownloader()
        self._update_check: asyncio.Task[updates.Release | None] | None = None
        self.failures: list[tuple[str, str]] = []

    async def run(self) -> updates.Release | None:
        logger.info("Starting application")

        skipped: list[str] = []

        def fail(path: Path, reason: str) -> None:
            self.failures.append((path.name, reason))
            self._console.print_song_error(f"{path.name} — {reason}")

        def on_file_error(path: Path, error: BaseException | None) -> None:
            if isinstance(error, UnicodeError):
                fail(path, "Invalid UTF-8 text")
            elif isinstance(error, SongInputError):
                fail(path, str(error))
            elif isinstance(error, FileNotFoundError):
                fail(path, "Input file no longer exists")
            elif isinstance(error, PermissionError):
                fail(path, "Permission denied reading input")
            elif error is None:
                fail(path, "Missing or invalid YouTube ID")
            else:
                fail(path, "Could not read input file")

        def shared_video(path: Path, first: Path, video_id: str) -> None:
            self._console.print_warning(
                path.name,
                f"Shares YouTube ID {video_id} with {first.name}",
            )

        files = await asyncio.to_thread(
            list,
            self._parser.iter_sources(
                on_error=on_file_error,
                on_skip=lambda path: skipped.append(path.name),
                on_shared_video=shared_video,
            ),
        )

        self._console.print_song_count(len(files))
        if not files and not self.failures and not skipped:
            return None

        processed = 0
        try:
            with self._console.batch_progress():
                # Process one song at a time so only one video encoder can run.
                for idx, source in enumerate(files, 1):
                    self._console.print_song_start(
                        idx=idx, total=len(files), name=source.stem
                    )
                    try:
                        await self._prepare_song(source)
                    except SongReadError as error:
                        on_file_error(source, error.__cause__)
                    except YoutubeDownloaderException as error:
                        fail(source, error.reason)
                    except replaygain.ReplayGainError:
                        fail(source, "Could not add volume tags (ReplayGain)")
                    except OSError as error:
                        logger.error("Could not save song %s: %s", source.stem, error)
                        if isinstance(error, PermissionError):
                            fail(source, "Permission denied saving song")
                        elif error.errno == errno.ENOSPC:
                            fail(source, "Not enough disk space to save song")
                        else:
                            fail(source, "Could not save song files")
                    else:
                        self._console.print_song_success()
                        processed += 1
        finally:
            # An interrupt must not hide the songs finished so far.
            self._console.print_summary(
                processed=processed, failures=self.failures, skipped=skipped
            )
        logger.info("Finished application")
        check, self._update_check = self._update_check, None
        return await check if check else None

    async def _finish_before_cleanup[T](self, work: Coroutine[object, object, T]) -> T:
        # Cancelling to_thread doesn't stop its worker from writing to staging.
        task = asyncio.create_task(work)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            self._youtube_downloader.cancel()
            try:
                self._console.print_song_step("⚠ Stopping…")
            finally:
                # Neither a closed output pipe nor further cancellation requests
                # may cut the wait short.
                drain = asyncio.gather(task, return_exceptions=True)
                while not drain.done():
                    try:
                        await asyncio.shield(drain)
                    except asyncio.CancelledError:
                        continue
            raise

    async def _prepare_song(self, source: Path) -> None:
        file = await asyncio.to_thread(self._parser.read_song, source)
        self._console.print_song_step("Parsed song file")
        video_id = file.video_id
        base = self._output_dir / source.stem / source.stem
        if base.parent.is_symlink() or base.parent.is_junction():
            raise OSError("Song directory cannot be a symlink or junction")
        settings = self._youtube_downloader.media_settings(video_id)
        cached = await asyncio.to_thread(media_pair.verified_pair, base, settings)
        base.parent.mkdir(parents=True, exist_ok=True)
        with staging_directory(base.parent) as directory:
            staged = directory / base.name
            if cached:
                self._console.print_song_step("Reusing verified audio and video")
                with self._console.print_song_step_spinner(
                    "Checking ReplayGain"
                ) as update:
                    audio, gain = await self._finish_before_cleanup(
                        asyncio.to_thread(
                            replaygain.stage,
                            cached.audio,
                            staged.parent,
                            on_analyze=lambda: update("Analyzing loudness"),
                        )
                    )
            else:
                audio, gain = await self._download_and_tag(video_id, staged)
            if gain is None:
                self._console.print_song_step("ReplayGain already present")

            def save_song() -> Path | None:
                artwork, image = cover.find(source, audio, base)
                if artwork:
                    file.headers["COVER"] = artwork.name
                self._parser.write_file(file, audio=audio, directory=staged.parent)
                if cached:
                    media_pair.publish_update(cached, audio, Path(f"{staged}.txt"))
                else:
                    media_pair.publish(staged, audio, base.parent, settings)
                if artwork and image:
                    try:
                        cover.save(artwork, image)
                    except OSError:
                        return None
                return artwork

            with self._console.print_song_step_spinner("Saving song files"):
                artwork = await self._finish_before_cleanup(
                    asyncio.to_thread(save_song)
                )
            if gain is not None:
                self._console.print_song_step(f"ReplayGain tags written ({gain})")
            if artwork:
                self._console.print_song_step(f"Cover art: {artwork.name}")
            else:
                self._search_cover(source.stem)

    async def _download_and_tag(
        self, video_id: str, staged: Path
    ) -> tuple[Path, str | None]:
        if self._update_check is None and self._console.interactive:
            self._update_check = asyncio.create_task(
                asyncio.to_thread(updates.available, self._output_dir)
            )
        gain = None
        with self._console.download_progress(video_id) as on_progress:

            def report(stage: str) -> None:
                if on_progress:
                    on_progress("audio", stage, None, None, None)
                else:
                    logger.info("%s", stage)

            def process_audio(path: Path) -> None:
                nonlocal gain
                report("Checking ReplayGain")
                try:
                    _, gain = replaygain.stage(
                        path,
                        staged.parent,
                        on_analyze=lambda: report("Analyzing loudness"),
                    )
                except replaygain.ReplayGainError as error:
                    raise YoutubeDownloaderException(
                        reason="Could not add volume tags (ReplayGain)"
                    ) from error

            audio = await self._finish_before_cleanup(
                self._youtube_downloader.download_pair(
                    video_id,
                    staged,
                    on_progress=on_progress,
                    process_audio=process_audio,
                )
            )
        return audio, gain

    def _search_cover(self, name: str) -> None:
        encoded_query = urllib.parse.quote(f"{name} Spotify Cover")
        url = f"https://www.google.com/search?tbm=isch&q={encoded_query}"
        logger.info("Searched cover URL: %s", url)
        self._console.print_search_cover(
            name=name,
            url=url,
        )
