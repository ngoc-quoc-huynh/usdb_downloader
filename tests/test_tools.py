import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).parents[1]
GYAN = "github:GyanD/codexffmpeg"


def test_windows_ffmpeg_is_locked_with_a_checksum() -> None:
    # Only the release workflow installs it, so nothing else notices a missing entry.
    tools = tomllib.loads((ROOT / "mise.toml").read_text("utf-8"))["tools"]
    lock = tomllib.loads((ROOT / "mise.lock").read_text("utf-8"))["tools"]
    version = tools[GYAN]["version"]
    checksums = [
        entry["platforms.windows-x64"]["checksum"]
        for entry in lock.get(GYAN, ())
        if entry["version"] == version and "platforms.windows-x64" in entry
    ]
    assert len(checksums) == 1
    assert re.fullmatch(r"sha256:[0-9a-fA-F]{64}", checksums[0])
