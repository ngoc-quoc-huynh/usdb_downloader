import hashlib
import logging
import re
import stat
from pathlib import Path
from tempfile import mkdtemp
from typing import NamedTuple

_RECORD = ".usdb-media.sha256"


class Record(NamedTuple):
    audio: Path
    settings: str
    audio_hash: str
    video_hash: str


def _digest(path: Path) -> str:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not info.st_size:
        raise OSError(f"Missing or invalid media: {path.name}")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _read_record(base: Path) -> Record | None:
    record = base.parent / _RECORD
    if not record.is_file(follow_symlinks=False):
        return None
    with record.open("rb") as stream:
        data = stream.read(256)
    fields = data.decode("ascii", errors="replace").split()
    if (
        len(data) == 256
        or len(fields) != 4
        or fields[0] not in (".m4a", ".mp3")
        or not all(re.fullmatch("[0-9a-f]{64}", field) for field in fields[1:])
    ):
        return None
    suffix, key, audio_hash, video_hash = fields
    return Record(Path(f"{base}{suffix}"), key, audio_hash, video_hash)


def verified_pair(base: Path, settings: bytes | None = None) -> Record | None:
    try:
        record = _read_record(base)
        if (
            record
            and (
                settings is None
                or record.settings == hashlib.sha256(settings).hexdigest()
            )
            and _digest(record.audio) == record.audio_hash
            and _digest(Path(f"{base}.mp4")) == record.video_hash
        ):
            return record
    except OSError:
        return None
    return None


def cached_audio(base: Path, settings: bytes) -> Path | None:
    record = verified_pair(base, settings)
    return record.audio if record else None


def _write_record(audio: Path, key: str, video_hash: str) -> Path:
    record = audio.parent / _RECORD
    record.write_text(
        f"{audio.suffix} {key} {_digest(audio)} {video_hash}\n", encoding="ascii"
    )
    return record


def publish_update(old: Record, audio: Path, text: Path | None = None) -> None:
    """Keep the verified video and its hash when tagging an existing pair."""
    destination = old.audio.parent
    if _read_record(old.audio.with_suffix("")) != old:
        raise OSError("Media record changed")
    if audio == old.audio:
        if text:
            text.replace(destination / text.name)
        return
    if audio.name != old.audio.name or _digest(old.audio) != old.audio_hash:
        raise OSError("Audio changed while tagging")
    record = _write_record(audio, old.settings, old.video_hash)
    # Commit the audio last so it stays in place even during a failed update.
    sources = [text] if text else []
    _replace([*sources, record, audio], destination)


def offline_record(original: Path) -> Record | None:
    """Distinguish an imported song from a damaged downloader cache."""
    cache = original.parent / _RECORD
    try:
        cache.lstat()
    except FileNotFoundError:
        return None
    record = verified_pair(original.with_suffix(""))
    if not record or record.audio != original:
        raise ValueError("Cache verification failed, audio left unchanged")
    return record


def publish(staged: Path, audio: Path, destination: Path, settings: bytes) -> None:
    video = Path(f"{staged}.mp4")
    record = _write_record(audio, hashlib.sha256(settings).hexdigest(), _digest(video))
    sources = [audio, video, Path(f"{staged}.txt"), record]
    # Retire an obsolete track only when the previous record identifies its bytes.
    old = _read_record(destination / staged.name)
    obsolete = None
    if old and old.audio.suffix != audio.suffix:
        try:
            if _digest(old.audio) == old.audio_hash:
                obsolete = old.audio
        except OSError:
            pass
    _replace(sources, destination, obsolete)


def _replace(
    sources: list[Path], destination: Path, obsolete: Path | None = None
) -> None:
    # Keep backups outside staging so even a failed rollback leaves them intact.
    backup = Path(mkdtemp(prefix=".previous-", dir=destination))
    replaced: list[tuple[Path, bool]] = []
    try:
        for source in sources:
            target = destination / source.name
            if target.is_symlink() or (target.exists() and not target.is_file()):
                raise OSError(f"Invalid media destination: {target.name}")
            if source == sources[-1] and obsolete is None:
                # The final replace is atomic. No later operation needs rollback.
                source.replace(target)
                break
            existed = target.exists()
            replaced.append((target, existed))
            if existed:
                target.replace(backup / target.name)
            source.replace(target)
        if obsolete:
            obsolete.replace(backup / obsolete.name)
    except (OSError, KeyboardInterrupt) as error:
        # A signal can arrive as the final atomic rename returns. The new
        # audio and record are already a complete pair in that case.
        if (
            isinstance(error, KeyboardInterrupt)
            and not obsolete
            and not sources[-1].exists()
        ):
            _discard_backup(backup)
            raise
        for target, existed in reversed(replaced):
            previous = backup / target.name
            try:
                if previous.exists():
                    previous.replace(target)
                elif not existed:
                    target.unlink(missing_ok=True)
            except OSError:
                logging.getLogger(__name__).exception("Rollback failed for %s", target)
        if not any(backup.iterdir()):
            backup.rmdir()
        raise
    _discard_backup(backup)


def _discard_backup(backup: Path) -> None:
    for previous in backup.iterdir():
        previous.unlink()
    backup.rmdir()
