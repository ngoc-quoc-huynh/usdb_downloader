import hashlib
import json
import os
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch
from zipfile import ZipFile

import pytest

from usdb_downloader import main, portable, updates
from usdb_downloader.portable import MACOS, WINDOWS


@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ("v2.10.0", "v2.10.0"),
        ("v2.9.0", None),
        ("v2.8.9", None),
        ("v3.0.0-rc1", None),
        ("v3.0.0\n[link=bad]", None),
    ],
)
def test_stable_releases_only(tmp_path: Path, tag: str, expected: str | None) -> None:
    with (
        patch.object(updates, "HTTPSConnection") as connect,
        patch.object(updates, "version", return_value="2.9.0"),
    ):
        response = connect.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({"tag_name": tag}).encode()
        assert updates.available(tmp_path) == (
            updates.Release(expected) if expected else None
        )


def test_windows_notice_requires_matching_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(portable, "RUNTIME", tmp_path)
    monkeypatch.setattr(portable, "BUNDLE", WINDOWS)
    with patch.object(updates, "HTTPSConnection") as connect:
        response = connect.return_value.getresponse.return_value
        response.status = 200
        asset = {"name": WINDOWS.archive, "state": "uploaded"}
        wrong = {
            "name": MACOS.archive,
            "state": "uploaded",
            "digest": "sha256:" + "b" * 64,
        }
        release = {"tag_name": "v99.0.0", "assets": [wrong, asset]}
        response.read.return_value = json.dumps(release).encode()
        assert updates.available(tmp_path) is None
        with pytest.raises(updates.UpdateError):
            updates.latest()
        asset["digest"] = "sha256:" + "a" * 64
        response.read.return_value = json.dumps(release).encode()
        os.utime(tmp_path / ".usdb-update-check", (0, 0))
        assert updates.available(tmp_path) == updates.Release(
            "v99.0.0", asset["digest"]
        )


def test_network_failure_is_silent_and_rate_limited(tmp_path: Path) -> None:
    with patch.object(updates, "HTTPSConnection", side_effect=TimeoutError) as connect:
        assert updates.available(tmp_path) is None
        assert updates.available(tmp_path) is None
        connect.assert_called_once()


def test_concurrent_check_skips_busy_library(tmp_path: Path) -> None:
    lock = tmp_path / ".usdb-update-check.lock"
    lock.mkdir()
    with patch.object(updates, "latest") as latest:
        assert updates.available(tmp_path) is None
        latest.assert_not_called()
        assert lock.is_dir()
        lock.rmdir()
        updates.available(tmp_path)
        latest.assert_called_once()
        assert not lock.exists()


def test_failed_marker_replace_releases_lock(tmp_path: Path) -> None:
    with (
        patch.object(Path, "replace", side_effect=PermissionError),
        patch.object(updates, "latest") as latest,
    ):
        assert updates.available(tmp_path) is None
        latest.assert_not_called()
    assert not list(tmp_path.iterdir())


@pytest.fixture
def windows_exe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    exe = tmp_path / "usdb-downloader.exe"
    exe.write_bytes(b"old")
    runtime = tmp_path / "runtime-v2.0.0"
    runtime.mkdir()
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.setattr(portable, "BUNDLE", WINDOWS)
    monkeypatch.setattr(portable, "RUNTIME", runtime)
    monkeypatch.setattr(updates, "version", MagicMock(return_value="2.0.0"))
    return exe


def _archive(*, unsafe: bool = False) -> BytesIO:
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("usdb-downloader.exe", b"new")
        for tool in ("deno", "ffmpeg", "ffprobe"):
            archive.writestr(f"runtime-v3.0.0/{tool}.exe", b"tool")
        if unsafe:
            archive.writestr("runtime-v3.0.0/../../song.mp3", b"bad")
    data.seek(0)
    return data


def _release(data: BytesIO) -> updates.Release:
    digest = hashlib.sha256(data.getvalue()).hexdigest()
    return updates.Release("v3.0.0", f"sha256:{digest}")


@pytest.fixture
def version_check(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    run = MagicMock()
    run.return_value.stdout = b"cli 3.0.0"
    monkeypatch.setattr(subprocess, "run", run)
    return run


def test_windows_install_keeps_previous_version(
    windows_exe: Path, version_check: MagicMock
) -> None:
    data = _archive()
    with patch.object(updates, "urlopen", return_value=data) as opened:
        updates.install(_release(data))

    assert opened.call_args.kwargs["timeout"] > 0
    version_check.assert_called_once()
    folder = windows_exe.parent
    assert windows_exe.read_bytes() == b"new"
    assert (folder / "usdb-downloader-v2.0.0.exe").read_bytes() == b"old"
    assert (folder / "runtime-v2.0.0").is_dir()
    assert (folder / "runtime-v3.0.0/deno.exe").is_file()


@pytest.mark.parametrize("problem", ["checksum", "oversized", "unsafe", "version"])
def test_invalid_update_leaves_installation_unchanged(
    windows_exe: Path,
    version_check: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    problem: str,
) -> None:
    folder = windows_exe.parent
    song = folder / "song.mp3"
    song.write_bytes(b"song")
    before = set(folder.iterdir())
    data = _archive(unsafe=problem == "unsafe")
    release = _release(data)
    if problem == "checksum":
        data.write(b"changed")
        data.seek(0)
    elif problem == "oversized":
        monkeypatch.setattr(updates, "_MAX_DOWNLOAD", len(data.getvalue()) - 1)
    elif problem == "version":
        version_check.return_value.stdout = b"cli 2.0.0"

    with (
        patch.object(updates, "urlopen", return_value=data),
        pytest.raises(updates.UpdateError),
    ):
        updates.install(release)

    assert version_check.called == (problem == "version")
    assert set(folder.iterdir()) == before
    assert windows_exe.read_bytes() == b"old"
    assert song.read_bytes() == b"song"


@pytest.mark.parametrize("interrupt_after", ["runtime", "backup", "install"])
def test_interrupted_windows_update_keeps_a_working_installation(
    windows_exe: Path,
    version_check: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    interrupt_after: str,
) -> None:
    folder = windows_exe.parent
    before = set(folder.iterdir())
    backup = folder / "usdb-downloader-v2.0.0.exe"
    runtime = folder / "runtime-v3.0.0"
    interrupt_at = {"runtime": runtime, "backup": backup, "install": windows_exe}
    rename = Path.rename

    def interrupt(path: Path, target: Path) -> Path:
        result = rename(path, target)
        if target == interrupt_at[interrupt_after]:
            raise KeyboardInterrupt
        return result

    monkeypatch.setattr(Path, "rename", interrupt)
    data = _archive()
    with (
        patch.object(updates, "urlopen", return_value=data),
        pytest.raises(KeyboardInterrupt),
    ):
        updates.install(_release(data))

    version_check.assert_called_once()
    if interrupt_after == "install":
        assert windows_exe.read_bytes() == b"new"
        assert backup.read_bytes() == b"old"
        assert (runtime / "deno.exe").is_file()
        assert (folder / "runtime-v2.0.0").is_dir()
    else:
        assert windows_exe.read_bytes() == b"old"
        assert set(folder.iterdir()) == before


def test_failed_windows_switch_restores_executable(
    windows_exe: Path, version_check: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    rename = Path.rename

    def fail_switch(path: Path, target: Path) -> Path:
        if path.name == windows_exe.name and target == windows_exe:
            raise PermissionError
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", fail_switch)
    before = set(windows_exe.parent.iterdir())
    data = _archive()
    with (
        patch.object(updates, "urlopen", return_value=data),
        pytest.raises(PermissionError),
    ):
        updates.install(_release(data))

    version_check.assert_called_once()
    assert windows_exe.read_bytes() == b"old"
    assert set(windows_exe.parent.iterdir()) == before


def test_mac_build_offers_download_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(portable, "BUNDLE", MACOS)
    monkeypatch.setattr(portable, "RUNTIME", tmp_path)
    with (
        patch.object(updates, "HTTPSConnection") as connect,
        patch.object(updates, "install") as install,
        patch.object(main, "Console") as console,
    ):
        response = connect.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"tag_name":"v99.0.0"}'
        release = updates.available(tmp_path)
        assert release == updates.Release("v99.0.0")
        assert main._update(console, release) == 0
        assert "Download the Mac archive" in console.update_status.call_args.args[0]
        console.confirm_update.assert_not_called()
        install.assert_not_called()
