"""Local library operations on finished UltraStar songs."""

import os
import shutil
import subprocess
from functools import cache
from typing import TYPE_CHECKING

from usdb_downloader import media_pair, replaygain
from usdb_downloader.parser import Parser
from usdb_downloader.portable import tool
from usdb_downloader.staging import staging_directory

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from pathlib import Path

    from usdb_downloader.console import Console

# Exclude playlists and network protocols from both kinds of check.
_LOCAL_INPUT = [
    "-protocol_whitelist",
    "file",
    "-format_whitelist",
    "mov,mp3,ogg,flac,wav,matroska,avi,flv,asf,mpeg,mpegts",
]


def _media(directory: Path, name: str, kind: str) -> Path:
    if not name:
        raise ValueError(f"Missing {kind} reference")
    if (
        name in (".", "..")
        or any(c in name for c in "/\\\0")
        or (os.name == "nt" and ":" in name)
    ):
        raise ValueError(f"{kind.title()} must be a plain file name in the song folder")
    path = directory / name
    if not path.is_file(follow_symlinks=False) or not path.stat().st_size:
        raise ValueError(f"{kind.title()} file is missing, empty or not a regular file")
    return path


def _probe(path: Path, stream: str) -> bool:
    result = subprocess.run(
        [
            tool("ffprobe"),
            "-v",
            "error",
            *_LOCAL_INPUT,
            "-select_streams",
            stream,
            "-show_entries",
            "stream=codec_name",
            "-of",
            "csv=p=0",
            str(path.absolute()),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=15,
    )
    return result.returncode == 0 and result.stdout.strip() not in (b"", b"unknown")


def _decode(path: Path, stream: str) -> bool:
    result = subprocess.run(
        [
            tool("ffmpeg"),
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-abort_on",
            "empty_output",
            "-threads",
            "2",
            "-filter_threads",
            "1",
            *_LOCAL_INPUT,
            "-i",
            str(path.absolute()),
            "-map",
            f"0:{stream}",
            "-f",
            "null",
            "-",
        ],
        stderr=subprocess.DEVNULL,
        timeout=600,
    )
    return result.returncode == 0


def _tag_warnings(audio: Path) -> list[str]:
    if not replaygain.supports(audio):
        return ["ReplayGain unchecked for this format"]
    try:
        if not replaygain.inspect(audio).ready:
            return [
                "No valid volume tags (ReplayGain). Run --normalize-only to add them"
            ]
    except replaygain.ReplayGainError:
        return ["Unreadable ReplayGain tags"]
    return []


def _check(
    audio: Path, headers: dict[str, str], inspect: Callable[[Path, str], bool | None]
) -> list[str]:
    def check_track(path: Path, kind: str) -> list[str]:
        readable = inspect(path, "V:0" if kind == "video" else "a:0")
        if readable is None:
            raise ValueError(f"Timed out checking {kind}")
        if not readable:
            raise ValueError(f"Unreadable or unsupported {kind}")
        return [] if kind == "video" else _tag_warnings(path)

    warnings = check_track(audio, "audio")
    for kind in ("instrumental", "video", "cover"):
        if name := headers.get(kind.upper()):
            try:
                path = _media(audio.parent, name, kind)
                if kind == "instrumental" and path != audio:
                    warnings.extend(
                        f"Instrumental: {issue}" for issue in check_track(path, kind)
                    )
                elif kind == "video":
                    check_track(path, kind)
            except ValueError as error:
                warnings.append(str(error))
            except OSError, subprocess.TimeoutExpired:
                warnings.append(f"Could not inspect {kind}")
    return warnings


def _normalize(audio: Path, main_audio: Path) -> str | None:
    if not replaygain.supports(audio):
        raise ValueError("Only MP3 and M4A support offline tagging")
    before = audio.stat(follow_symlinks=False)
    metadata = replaygain.inspect(audio)
    if metadata.ready:
        return None
    # A downloader record covers the main audio and video only. Verify it
    # before editing a separate backing track, but don't replace its hash.
    record = media_pair.offline_record(main_audio)
    with staging_directory(audio.parent) as directory:
        staged, gain = replaygain.stage(audio, directory, metadata=metadata)
        if gain is None:
            return None
        after = audio.stat(follow_symlinks=False)
        if (before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_ino,
            after.st_size,
            after.st_mtime_ns,
        ):
            raise ValueError("Audio changed while tagging")
        if record and audio == main_audio:
            media_pair.publish_update(record, staged)
        else:
            staged.replace(audio)
    return gain


class _Scan:
    def __init__(self, root: Path, console: Console, normalize: bool) -> None:
        self.root = root
        self.console = console
        self.normalize = normalize
        self.passed = self.warnings = 0
        self.failures: list[tuple[str, str]] = []
        self.seen: set[Path] = set()
        self.first_use: dict[tuple[int, int], str] = {}
        self.results: list[tuple[str, str]] = []

    def fail(self, reason: str) -> None:
        self.results.append(("failed", reason))

    def report(self, label: str) -> None:
        if self.results:
            self.console.library_song(label, self.results)
            self.failures.extend(
                (label, reason) for status, reason in self.results if status == "failed"
            )
            self.results.clear()

    def inaccessible(self, error: OSError) -> None:
        self.fail("Cannot read directory")
        self.report(error.filename or str(self.root))

    def decode(self, path: Path, stream: str) -> bool | None:
        label = path.relative_to(self.root)
        with self.console.print_song_step_spinner(f"Decoding {label}"):
            try:
                return _decode(path, stream)
            except subprocess.TimeoutExpired:
                # Cache timeouts too, so another chart won't retry a long decode.
                return None

    def normalize_track(self, track: Path, main_audio: Path, label: str) -> None:
        # Atomic replacement changes the inode, so deduplicate by filename.
        if track in self.seen:
            return
        self.seen.add(track)
        prefix = "" if track == main_audio else "Instrumental: "
        try:
            with self.console.print_song_step_spinner(
                f"Checking ReplayGain for {label}"
            ):
                gain = _normalize(track, main_audio)
        except replaygain.ReplayGainError:
            reason = "Could not add volume tags (ReplayGain)"
        except ValueError as error:
            reason = str(error)
        except OSError:
            reason = "Could not read or save audio"
        else:
            status = (
                f"ReplayGain tags written ({gain})"
                if gain
                else "ReplayGain already present"
            )
            self.results.append(("passed", prefix + status))
            self.passed += 1
            return
        self.fail(prefix + reason)

    def process_song(
        self, source: Path, inspect: Callable[[Path, str], bool | None]
    ) -> None:
        label = str(source.relative_to(self.root))
        try:
            if not source.is_file(follow_symlinks=False):
                raise ValueError("Song file is a link or not a regular file")
            headers = Parser.local_headers(source)
            if headers is None:
                return
            audio = _media(source.parent, Parser.local_audio(headers), "audio")
            if self.normalize:
                self.normalize_track(audio, audio, label)
                if backing := headers.get("INSTRUMENTAL"):
                    track = _media(source.parent, backing, "instrumental")
                    self.normalize_track(track, audio, f"{label} (instrumental)")
                return

            issues = _check(audio, headers, inspect)
            info = audio.stat()
            first = self.first_use.setdefault((info.st_dev, info.st_ino), source.name)
            if first != source.name:
                issues.append(f"Uses the same audio file as {first}")
        except UnicodeError:
            self.fail("Song header is not UTF-8")
        except ValueError as error:
            self.fail(str(error))
        except subprocess.TimeoutExpired:
            self.fail("Timed out checking audio")
        except OSError:
            self.fail("Could not read song or inspect media")
        else:
            if issues:
                self.warnings += 1
                self.results.extend(("warning", issue) for issue in issues)
            else:
                self.passed += 1
        finally:
            # An interrupt must not hide tracks that were already tagged.
            self.report(label)


def _is_song(path: Path) -> bool:
    try:
        return Parser.local_headers(path) is not None
    except OSError, ValueError:
        return True  # Processing it reports the problem.


def _folders(root: Path, on_error: Callable[[OSError], None]) -> Generator[list[Path]]:
    """Yield the text files of each folder."""
    for directory, dirs, files in root.walk(on_error=on_error):
        dirs[:] = sorted(
            d
            for d in dirs
            if not d.startswith(".") and not (directory / d).is_junction()
        )
        yield [directory / f for f in sorted(files) if f.lower().endswith(".txt")]


def run(
    root: Path, console: Console, *, normalize: bool = False, deep: bool = False
) -> int:
    hint = "Use -o to choose your song library."
    if not root.exists(follow_symlinks=False):
        console.print_failure(f"Song library not found: {root}", hint)
        return 1
    if not root.is_dir() or root.is_symlink() or root.is_junction():
        console.print_failure(
            f"Song library must be a folder, not a file or link: {root}", hint
        )
        return 1
    program = "ffmpeg" if deep or normalize else "ffprobe"
    if not shutil.which(tool(program)):
        console.print_failure(f"{program} not installed")
        return 1

    scan = _Scan(root, console, normalize)
    folders = _folders(root, scan.inaccessible)
    # Count the songs first to show overall progress.
    folders = [[path for path in paths if _is_song(path)] for paths in folders]
    remaining = sum(map(len, folders))
    if not remaining and not scan.failures:
        console.print_failure("No UltraStar songs found", hint)
        return 1
    try:
        with console.library_progress(remaining) as advance:
            for paths in folders:
                # Duets and alternate charts often share media in the same folder.
                inspect = cache(scan.decode) if deep else _probe
                scan.seen.clear()
                scan.first_use.clear()
                for path in paths:
                    scan.process_song(path, inspect)
                    remaining -= 1
                    advance()
    finally:
        # An interrupt must not hide the problems found so far.
        console.library_summary(scan.passed, scan.warnings, scan.failures, remaining)
    return int(bool(scan.failures))
