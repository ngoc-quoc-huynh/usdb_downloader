import os
import subprocess
import sys
from pathlib import Path

import pytest

from usdb_downloader.staging import staging_directory


def test_cleanup_only_removes_current_work(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import os, sys
from pathlib import Path
from usdb_downloader.staging import staging_directory

with staging_directory(Path(sys.argv[1])) as stage:
    (stage / "video.part").write_bytes(b"partial")
    print(stage, flush=True)
    os._exit(0)
""",
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    )
    abandoned = Path(result.stdout.strip())
    assert (abandoned / "video.part").is_file()
    personal = abandoned / "song.txt"
    personal.write_text("keep")
    (abandoned / ".usdb-work").touch()
    unrelated = tmp_path / ".usdb-stage-other"
    unrelated.mkdir()
    song = unrelated / "song.txt"
    song.write_text("keep")
    with staging_directory(tmp_path) as active:
        assert personal.read_text() == "keep"
        media = active / "video.part"
        media.write_bytes(b"active")
        with staging_directory(tmp_path) as other:
            assert media.read_bytes() == b"active"
            assert other != active
        assert not other.exists()
    assert not active.exists()
    assert song.read_text() == "keep"


@pytest.mark.skipif(os.name == "nt", reason="Creating links may require elevation")
def test_cleanup_skips_linked_folders(tmp_path: Path) -> None:
    target = tmp_path / "songs"
    target.mkdir()
    marker = target / ".usdb-work"
    marker.touch()
    link = tmp_path / ".usdb-stage-link"
    link.symlink_to(target, target_is_directory=True)
    with staging_directory(tmp_path):
        assert link.is_symlink()
        assert marker.exists()
