"""Private work directories for downloads, tagging and updates."""

from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator


@contextmanager
def staging_directory(parent: Path) -> Generator[Path]:
    # A previous run's directory may contain files we didn't create.
    with TemporaryDirectory(
        dir=parent, prefix=".usdb-stage-", ignore_cleanup_errors=True
    ) as directory:
        yield Path(directory)
