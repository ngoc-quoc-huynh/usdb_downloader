import hashlib
import logging
from pathlib import Path
from tempfile import mkdtemp

_RECORD = ".usdb-media.sha256"


def _fingerprint(base: Path, settings: bytes) -> bytes:
    digest = hashlib.sha256(settings)
    for extension in ("mp3", "mp4"):
        path = Path(f"{base}.{extension}")
        if not path.is_file(follow_symlinks=False) or not path.stat().st_size:
            raise OSError(f"Missing or invalid media: {path.name}")
        with path.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.hexdigest().encode("ascii")


def is_current(base: Path, settings: bytes) -> bool:
    record = base.parent / _RECORD
    try:
        if not record.is_file(follow_symlinks=False):
            return False
        with record.open("rb") as stream:
            expected = stream.read(65)
        return len(expected) == 64 and expected == _fingerprint(base, settings)
    except OSError:
        return False


def publish(staged: Path, destination: Path, settings: bytes) -> None:
    record = staged.parent / _RECORD
    record.write_bytes(_fingerprint(staged, settings))
    # Keep backups outside staging so even a failed rollback leaves them intact.
    backup = Path(mkdtemp(prefix=".previous-", dir=destination))
    replaced: list[Path] = []
    try:
        for source in (Path(f"{staged}.mp3"), Path(f"{staged}.mp4"), record):
            target = destination / source.name
            if target.is_symlink() or (target.exists() and not target.is_file()):
                raise OSError(f"Invalid media destination: {target.name}")
            if target.exists():
                target.replace(backup / target.name)
            replaced.append(target)
            source.replace(target)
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
