"""Local library operations on finished UltraStar songs."""

import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from usdb_downloader import media_pair, replaygain
from usdb_downloader.parser import Parser

if TYPE_CHECKING:
    from usdb_downloader.console import Console


def _media(directory: Path, name: str, kind: str) -> Path:
    if not name:
        raise ValueError(f"Missing {kind} reference")
    if (
        name in (".", "..")
        or any(c in name for c in "/\\\0")
        or (os.name == "nt" and ":" in name)
    ):
        raise ValueError(f"Unsafe or unsupported {kind} path")
    path = directory / name
    if not path.is_file(follow_symlinks=False) or not path.stat().st_size:
        raise ValueError(f"Missing, empty or unsafe {kind} file")
    return path


def _probe(path: Path, stream: str) -> bool:
    # Restrict demuxers to local media. Never follow playlists or remote URLs.
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-format_whitelist",
            "mov,mp3,ogg,flac,wav,matroska,avi,mpeg,mpegts",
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


def _check_audio(audio: Path, kind: str = "audio") -> list[str]:
    if not _probe(audio, "a:0"):
        raise ValueError(f"Unreadable or unsupported {kind}")
    warnings: list[str] = []
    if audio.suffix.lower() not in (".mp3", ".m4a"):
        warnings.append("ReplayGain unchecked for this format")
    else:
        try:
            if not replaygain.has_tags(audio):
                warnings.append("Missing or invalid ReplayGain tags")
        except replaygain.ReplayGainError:
            warnings.append("Unreadable ReplayGain tags")
    return warnings


def _check(audio: Path, headers: dict[str, str]) -> list[str]:
    warnings = _check_audio(audio)
    for kind in ("instrumental", "video", "cover"):
        if name := headers.get(kind.upper()):
            try:
                path = _media(audio.parent, name, kind)
                if kind == "instrumental" and path != audio:
                    warnings.extend(
                        f"Instrumental: {issue}" for issue in _check_audio(path, kind)
                    )
                elif kind == "video" and not _probe(path, "V:0"):
                    warnings.append("Unreadable or unsupported video")
            except ValueError as error:
                warnings.append(str(error))
            except OSError, subprocess.TimeoutExpired:
                warnings.append(f"Could not inspect {kind}")
    return warnings


def _normalize(audio: Path, main_audio: Path) -> str | None:
    if audio.suffix.lower() not in (".mp3", ".m4a"):
        raise ValueError("Only MP3 and M4A support offline tagging")
    if replaygain.has_tags(audio):
        return None
    before = audio.stat(follow_symlinks=False)
    # A downloader record covers the main audio and video only. Verify it
    # before editing a separate backing track, but don't replace its hash.
    record = media_pair.offline_record(main_audio)
    with TemporaryDirectory(dir=audio.parent) as directory:
        staged, gain = replaygain.stage(audio, Path(directory))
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


def run(root: Path, console: Console, *, normalize: bool = False) -> int:
    if not root.is_dir() or root.is_symlink() or root.is_junction():
        console.print_failure("Missing or unsafe output directory")
        return 1
    passed = warnings = failed = 0

    def inaccessible(error: OSError) -> None:
        nonlocal failed
        failed += 1
        console.library_issue(error.filename or str(root), "Cannot read directory")

    def normalize_track(track: Path, main_audio: Path, label: str) -> None:
        nonlocal passed, failed
        # Atomic replacement changes the inode, so deduplicate by filename.
        if track in seen:
            return
        seen.add(track)
        try:
            with console.print_song_step_spinner(f"Checking ReplayGain for {label}"):
                gain = _normalize(track, main_audio)
        except replaygain.ReplayGainError:
            reason = "Could not measure or tag audio for ReplayGain"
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
            console.print_song_step(f"{label} — {status}")
            passed += 1
            return
        failed += 1
        console.library_issue(label, reason)

    for directory, dirs, files in root.walk(on_error=inaccessible):
        seen: set[Path] = set()
        first_use: dict[tuple[int, int], str] = {}
        dirs[:] = [
            d
            for d in dirs
            if not d.startswith(".") and not (directory / d).is_junction()
        ]
        for name in sorted(files):
            if not name.lower().endswith(".txt"):
                continue
            source = directory / name
            label = str(source.relative_to(root))
            try:
                if not source.is_file(follow_symlinks=False):
                    raise ValueError("Unsafe song file")
                headers = Parser.local_headers(source)
                if headers is None:
                    continue
                audio = _media(directory, Parser.local_audio(headers), "audio")
                if normalize:
                    normalize_track(audio, audio, label)
                    if backing := headers.get("INSTRUMENTAL"):
                        track = _media(directory, backing, "instrumental")
                        normalize_track(track, audio, f"{label} (instrumental)")
                    continue
                issues = _check(audio, headers)
                info = audio.stat()
                first = first_use.setdefault((info.st_dev, info.st_ino), name)
                if first != name:
                    issues.append(f"Shares audio with {first}")
            except UnicodeError:
                reason = "Song header is not UTF-8"
            except ValueError as error:
                reason = str(error)
            except FileNotFoundError as error:
                reason = (
                    "ffprobe not installed"
                    if error.filename == "ffprobe"
                    else "File disappeared"
                )
            except OSError, subprocess.TimeoutExpired:
                reason = "Could not read song or inspect media"
            else:
                if issues:
                    warnings += 1
                    console.library_issue(label, ", ".join(issues), warning=True)
                else:
                    passed += 1
                continue
            failed += 1
            console.library_issue(label, reason)
    if not (passed or warnings or failed):
        console.print_failure("No UltraStar songs found")
        return 1
    console.library_summary(passed, warnings, failed)
    return int(failed > 0)
