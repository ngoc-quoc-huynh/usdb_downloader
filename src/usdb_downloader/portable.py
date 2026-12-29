"""Names shared by the portable builds, installer and media tools."""

import sys
from pathlib import Path
from typing import NamedTuple


class Bundle(NamedTuple):
    archive: str
    suffix: str

    def binary(self, name: str = "usdb-downloader") -> str:
        return name + self.suffix


MACOS = Bundle("usdb-downloader-macos-arm64.tar.gz", "")
WINDOWS = Bundle("usdb-downloader-windows-x64.zip", ".exe")
BUNDLE = MACOS if sys.platform == "darwin" else WINDOWS

_bundle = getattr(sys, "_MEIPASS", None)
RUNTIME = Path(_bundle) if _bundle else None


def runtime_name(tag: str) -> str:
    return f"runtime-{tag}"


def tool(name: str) -> str:
    return str(RUNTIME / BUNDLE.binary(name)) if RUNTIME else name
