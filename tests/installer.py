"""Install, reinstall and uninstall the Windows setup on a disposable machine."""

import os
import shutil
import subprocess
import sys
import winreg
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from usdb_downloader import updates
from usdb_downloader.portable import RUNTIME_MARKER, inventory

_OTHER_ENTRY = r"%USERPROFILE%\other tool"
_SILENT = ("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART")


def user_path() -> tuple[str, int]:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
        return winreg.QueryValueEx(key, "Path")


def settings_version() -> str:
    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        r"Software\Microsoft\Windows\CurrentVersion\Uninstall\usdb-downloader_is1",
    ) as key:
        return winreg.QueryValueEx(key, "DisplayVersion")[0]


def add_previous_version(app: Path) -> None:
    """Leave the files that an in-place update keeps for rollback."""
    (app / "usdb-downloader-v0.0.1.exe").touch()
    (app / "runtime-v0.0.1").mkdir()
    (app / "runtime-v0.0.1/old.txt").touch()


def check(setup: Path) -> None:
    app = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "USDB Downloader"
    exe = app / "usdb-downloader.exe"
    runtime = app / f"runtime-v{version('usdb-downloader')}"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
        winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ, _OTHER_ENTRY)

    with TemporaryDirectory() as folder:
        command = [setup, *_SILENT, "/PORTABLE=1", f"/DIR={folder}"]
        subprocess.run(command, check=True, timeout=300)
        assert {p.name for p in Path(folder).iterdir()} == {exe.name, runtime.name}
    assert user_path() == (_OTHER_ENTRY, winreg.REG_EXPAND_SZ)
    assert not app.exists()

    for _ in range(2):
        subprocess.run([setup, *_SILENT], check=True, timeout=300)
        # The second run must not add the folder again.
        assert user_path() == (f"{_OTHER_ENTRY};{app}", winreg.REG_EXPAND_SZ)
        assert {p.name for p in app.iterdir()} == {
            exe.name,
            runtime.name,
            "unins000.dat",
            "unins000.exe",
        }
        # Updates only clean up a version that still matches its checksums.
        assert inventory(runtime, exe)[0] == (runtime / RUNTIME_MARKER).read_bytes()
        add_previous_version(app)

    # An update shows its version in Settings, but only for the installed copy.
    assert settings_version() == version("usdb-downloader")
    updates._show_version(app.parent, "9.9.8")
    assert settings_version() == version("usdb-downloader")
    updates._show_version(app, "9.9.9")
    assert settings_version() == "9.9.9"

    # Setup cannot replace an open EXE. The installed version must survive that.
    with exe.open("rb"):
        failed = subprocess.run(
            [setup, *_SILENT, "/NOCLOSEAPPLICATIONS"], check=False, timeout=300
        )
    assert failed.returncode != 0

    command = shutil.which(
        "usdb-downloader", path=winreg.ExpandEnvironmentStrings(user_path()[0])
    )
    assert command and Path(command) == exe
    output = subprocess.check_output([command, "--version"], text=True, timeout=60)
    assert output.split()[-1] == version("usdb-downloader")

    (app / "my song.txt").touch()
    (app / ".usdb-stage-interrupted").mkdir()
    subprocess.run([app / "unins000.exe", *_SILENT], check=True, timeout=300)
    # The uninstaller continues from a temporary copy to delete itself.
    deadline = monotonic() + 60
    while (left := {p.name for p in app.iterdir()}) != {"my song.txt"}:
        assert monotonic() < deadline, left
        sleep(0.5)
    assert user_path() == (_OTHER_ENTRY, winreg.REG_EXPAND_SZ)


if __name__ == "__main__":
    if os.getenv("CI") != "true":
        raise SystemExit("This replaces your user PATH. Run it only in CI.")
    check(Path(sys.argv[1]).resolve())
    print("Tested install, reinstall and uninstall")
