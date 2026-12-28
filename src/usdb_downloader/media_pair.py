import hashlib
import logging
import stat
from pathlib import Path
from tempfile import mkdtemp
from typing import NamedTuple

_RECORD = ".usdb-media.sha256"


class _Record(NamedTuple):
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


def _read_record(base: Path) -> _Record | None:
    record = base.parent / _RECORD
    if not record.is_file(follow_symlinks=False):
        return None
    with record.open("rb") as stream:
        fields = stream.read(256).decode("ascii", errors="replace").split()
    if len(fields) != 4 or fields[0] not in (".m4a", ".mp3"):
        return None
    suffix, key, audio_hash, video_hash = fields
    return _Record(Path(f"{base}{suffix}"), key, audio_hash, video_hash)


def cached_audio(base: Path, settings: bytes) -> Path | None:
    try:
        record = _read_record(base)
        if (
            record
            and record.settings == hashlib.sha256(settings).hexdigest()
            and _digest(record.audio) == record.audio_hash
            and _digest(Path(f"{base}.mp4")) == record.video_hash
        ):
            return record.audio
    except OSError:
        return None
    return None


def _write_record(audio: Path, key: str, video_hash: str) -> Path:
    record = audio.parent / _RECORD
    record.write_text(
        f"{audio.suffix} {key} {_digest(audio)} {video_hash}\n", encoding="ascii"
    )
    return record


def publish_update(staged: Path, audio: Path, destination: Path) -> None:
    """Keep the verified video and its hash when tagging an existing pair."""
    text = Path(f"{staged}.txt")
    if audio.parent == destination:
        text.replace(destination / text.name)
        return
    old = _read_record(destination / staged.name)
    if not old or old.audio.name != audio.name:
        raise OSError("Media record changed")
    record = _write_record(audio, old.settings, old.video_hash)
    # Commit the audio last so it stays in place even during a failed update.
    _replace([text, record, audio], destination)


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
    replaced: list[Path] = []
    try:
        for source in sources:
            target = destination / source.name
            if target.is_symlink() or (target.exists() and not target.is_file()):
                raise OSError(f"Invalid media destination: {target.name}")
            if source == sources[-1] and obsolete is None:
                # The final replace is atomic. No later operation needs rollback.
                source.replace(target)
                break
            if target.exists():
                target.replace(backup / target.name)
            replaced.append(target)
            source.replace(target)
        if obsolete:
            obsolete.replace(backup / obsolete.name)
    except OSError:
        for target in reversed(replaced):
            previous = backup / target.name
            try:
                if previous.exists():
                    previous.replace(target)
                else:
                    target.unlink(missing_ok=True)
            except OSError:
                logging.getLogger(__name__).exception("Rollback failed for %s", target)
        if not any(backup.iterdir()):
            backup.rmdir()
        raise
    for previous in backup.iterdir():
        previous.unlink()
    backup.rmdir()
