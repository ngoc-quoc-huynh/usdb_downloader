from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Final

from usdb_downloader.models import File

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from pathlib import Path

logger = logging.getLogger(__name__)
logger.addHandler(logging.NullHandler())


class SongReadError(OSError):
    """A previously scanned song can no longer be loaded."""


class Parser:
    _ID_PATTERN: Final[re.Pattern[str]] = re.compile(
        r"(?:^|[:?&,;|#\s])[av]=([A-Za-z0-9_-]{11})(?=$|[?&,;|#\s])"
    )

    def __init__(self, input_dir: Path, output_dir: Path) -> None:
        self._input_dir = input_dir
        self._output_dir = output_dir
        logger.info(
            "Initialized parser with input directory %s and output directory %s",
            self._input_dir,
            self._output_dir,
        )

    @staticmethod
    def local_headers(path: Path) -> dict[str, str] | None:
        """Read a finished USDX song without interpreting #VIDEO as a YouTube ID."""
        headers: dict[str, str] = {}
        with path.open("rb") as stream:
            data = stream.read(65537)
        for line in data.splitlines():
            line = line.removeprefix(b"\xef\xbb\xbf").strip()
            if not line.startswith(b"#"):
                break
            key, _, value = line[1:].decode("utf-8").partition(":")
            if value.strip():
                headers[key.strip().upper()] = value.strip()
        else:
            if len(data) > 65536:
                raise ValueError("Song header too large")
        if not headers.keys() & {"AUDIO", "MP3", "TITLE", "ARTIST", "BPM"}:
            return None
        return headers

    @staticmethod
    def local_audio(headers: dict[str, str]) -> str:
        # USDX 1.0+ song formats give AUDIO priority over the legacy MP3 field.
        version = headers.get("VERSION", "0")
        if not re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,3}){0,2}", version):
            raise ValueError("Invalid song format version")
        if int(version.split(".")[0]) >= 1 and "AUDIO" in headers:
            return headers["AUDIO"]
        return headers.get("MP3", "")

    def iter_files(
        self,
        *,
        on_error: Callable[[Path, OSError | UnicodeError], None] | None = None,
    ) -> Generator[File]:
        yield from self._scan(self._parse_file, on_error)

    def iter_sources(
        self,
        *,
        on_error: Callable[[Path, OSError | UnicodeError], None] | None = None,
        on_skip: Callable[[Path], None] | None = None,
        on_shared_video: Callable[[Path, Path, str], None] | None = None,
    ) -> Generator[Path]:
        """Count valid songs without keeping headers or lyrics in memory."""
        first_use: dict[str, Path] = {}

        def scan_video(path: Path) -> Path | None:
            song = self._parse_file(path, video_only=True)
            if song is None:
                if on_skip:
                    on_skip(path)
                return None
            if on_shared_video:
                first = first_use.setdefault(song.video_id, path)
                if first != path:
                    on_shared_video(path, first, song.video_id)
            return path

        yield from self._scan(scan_video, on_error)

    def read_song(self, path: Path) -> File:
        # Re-read the ID together with the lyrics in case the input changed.
        try:
            song = self._parse_file(path)
        except (OSError, UnicodeError) as error:
            raise SongReadError(path) from error
        if song is None:
            raise SongReadError(path)
        return song

    def _scan[T](
        self,
        read: Callable[[Path], T | None],
        on_error: Callable[[Path, OSError | UnicodeError], None] | None,
    ) -> Generator[T]:
        if not self._input_dir.exists():
            logger.warning("Input directory %s is missing", self._input_dir)
            return

        logger.info("Start scanning input directory %s", self._input_dir)

        count = 0
        for path in self._input_dir.glob("*.txt"):
            try:
                song = read(path)
            except (OSError, UnicodeError) as error:
                logger.warning("Failed to read file %s: %s", path, error)
                if on_error is not None:
                    on_error(path, error)
                continue
            if song is not None:
                yield song
                count += 1

        logger.info("Scanned %d file(s)", count)

    def write_file(
        self, file: File, *, audio: Path | None = None, directory: Path | None = None
    ) -> None:
        output_file = (directory or self._output_dir / file.name) / f"{file.name}.txt"
        output_file.parent.mkdir(parents=True, exist_ok=True)
        with output_file.open("w", encoding="utf-8") as f:
            for key, value in file.headers.items():
                if audio and key in ("MP3", "AUDIO"):
                    value = audio.name
                f.write(f"#{key}:{value}\n")
            f.writelines(f"{line}\n" for line in file.lyrics)

        logger.info(
            "Wrote file %s to file %s",
            file.name,
            output_file,
        )

    def _parse_file(self, path: Path, *, video_only: bool = False) -> File | None:
        name = path.stem
        video_id: str | None = None
        headers: dict[str, str] = {}
        lyrics: list[str] = []

        logger.info("Start parsing file %s", name)

        with path.open("r", encoding="utf-8") as src:
            for raw_line in src:
                line = raw_line.lstrip()
                if line.startswith("#"):
                    key, _, value = line[1:].partition(":")
                    key = key.strip()
                    field = key.upper()
                    if field == "VIDEO":
                        video_id = self._extract_video_id(line)
                    elif not video_only and field not in ("MP3", "COVER"):
                        headers["AUDIO" if field == "AUDIO" else key] = value.strip()
                elif not video_only and line:
                    lyrics.append(line.rstrip("\n"))

        if video_id is None:
            logger.warning("File %s is missing video id", name)
            return None

        if video_only:
            return File(name=name, video_id=video_id)

        headers["COVER"] = f"{name}.jpg"
        headers["MP3"] = f"{name}.mp3"
        headers["VIDEO"] = f"{name}.mp4"

        logger.info("Parsed file %s", name)

        return File(
            name=name,
            video_id=video_id,
            headers=headers,
            lyrics=lyrics,
        )

    @staticmethod
    def _extract_video_id(line: str) -> str | None:
        match = Parser._ID_PATTERN.search(line)
        return match.group(1) if match else None
