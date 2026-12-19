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


def publish(staged: Path, audio: Path, destination: Path, settings: bytes) -> None:
    video = Path(f"{staged}.mp4")
    record = staged.parent / _RECORD
    key = hashlib.sha256(settings).hexdigest()
    record.write_text(
        f"{audio.suffix} {key} {_digest(audio)} {_digest(video)}\n", encoding="ascii"
    )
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
    # Keep backups outside staging so even a failed rollback leaves them intact.
    backup = Path(mkdtemp(prefix=".previous-", dir=destination))
    replaced: list[Path] = []
    try:
        for source in sources:
            target = destination / source.name
            if target.is_symlink() or (target.exists() and not target.is_file()):
                raise OSError(f"Invalid media destination: {target.name}")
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
