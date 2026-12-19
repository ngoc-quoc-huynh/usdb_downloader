from __future__ import annotations

import asyncio
import logging
import urllib.parse
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from usdb_downloader import media_pair
from usdb_downloader.parser import Parser
from usdb_downloader.youtube_downloader import (
    YoutubeDownloader,
    YoutubeDownloaderException,
)

if TYPE_CHECKING:
    from usdb_downloader.console import Console
    from usdb_downloader.models import File

logger = logging.getLogger(__name__)


class App:
    def __init__(
        self,
        input_dir: Path,
        output_dir: Path,
        console: Console,
    ) -> None:
        self._input_dir = input_dir
        self._output_dir = output_dir
        self._console = console
        self._parser = Parser(input_dir=input_dir, output_dir=output_dir)
        self._youtube_downloader = YoutubeDownloader()

    async def run(self) -> None:
        logger.info("Starting application")

        failed = 0

        def on_file_error(path: Path) -> None:
            nonlocal failed
            failed += 1
            self._console.print_song_error(f"Failed to read input file {path.name}")

        files = list(self._parser.iter_files(on_error=on_file_error))

        self._console.print_song_count(len(files))
        if not files:
            if failed:
                self._console.print_summary(processed=0, failed=failed)
            return

        processed = 0

        for idx, file in enumerate(files, 1):
            self._console.print_song_start(idx=idx, total=len(files), name=file.name)

            try:
                await self._prepare_song(file)
                self._console.print_song_step("Parsed song file")
                self._search_cover(file.name)

                self._console.print_song_success()
                processed += 1
            except YoutubeDownloaderException:
                self._console.print_song_error("Failed to download audio and video")
                failed += 1
            except OSError as error:
                logger.error("Could not save song %s: %s", file.name, error)
                self._console.print_song_error(f"Failed to save song {file.name}")
                failed += 1

        self._console.print_summary(processed=processed, failed=failed)
        logger.info("Finished application")

    async def _prepare_song(self, file: File) -> None:
        video_id = file.video_id
        base = self._output_dir / file.name / file.name
        if base.parent.is_symlink():
            raise OSError("Song directory cannot be a symlink")
        settings = self._youtube_downloader.media_settings(video_id)
        cached = await asyncio.to_thread(media_pair.cached_audio, base, settings)
        message = f"Downloading audio and video (ID: {video_id})"
        base.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=base.parent) as directory:
            staged = Path(directory) / base.name
            if cached:
                self._parser.write_file(file, audio=cached, directory=staged.parent)
                Path(f"{staged}.txt").replace(f"{base}.txt")
                self._console.print_song_step("Reusing verified audio and video")
                return

            with self._console.print_song_step_spinner(message):
                audio = await self._download_media(video_id, staged)
                self._parser.write_file(file, audio=audio, directory=staged.parent)
                await asyncio.to_thread(
                    media_pair.publish, staged, audio, base.parent, settings
                )
        self._console.print_song_step(message)

    async def _download_media(self, video_id: str, staged: Path) -> Path:
        audio, video = await asyncio.gather(
            self._youtube_downloader.download_audio(
                video_id=video_id, output_path=staged
            ),
            self._youtube_downloader.download_video(
                video_id=video_id, output_path=staged
            ),
            return_exceptions=True,
        )
        if isinstance(audio, BaseException):
            raise audio
        if isinstance(video, BaseException):
            raise video
        return audio

    def _search_cover(self, name: str) -> None:
        encoded_query = urllib.parse.quote(f"{name} Spotify Cover")
        url = f"https://www.google.com/search?tbm=isch&q={encoded_query}"
        logger.info("Searched cover URL: %s", url)
        self._console.print_search_cover(
            name=name,
            url=url,
        )
