import hashlib
import json
import os
import subprocess
import sys
import tarfile
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest

from usdb_downloader import main, portable, updates
from usdb_downloader.portable import MACOS, WINDOWS, Bundle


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


@pytest.mark.parametrize(
    ("bundle", "other"),
    [(WINDOWS, MACOS), (MACOS, WINDOWS)],
    ids=["windows", "macos"],
)
def test_portable_notice_requires_matching_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bundle: Bundle, other: Bundle
) -> None:
    monkeypatch.setattr(portable, "RUNTIME", tmp_path)
    monkeypatch.setattr(portable, "BUNDLE", bundle)
    with patch.object(updates, "HTTPSConnection") as connect:
        response = connect.return_value.getresponse.return_value
        response.status = 200
        asset = {"name": bundle.archive, "state": "uploaded"}
        wrong = {
            "name": other.archive,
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


@pytest.fixture(params=[WINDOWS, MACOS], ids=["windows", "macos"])
def bundle(request: pytest.FixtureRequest) -> Bundle:
    return request.param


@pytest.fixture
def portable_exe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bundle: Bundle
) -> Path:
    exe = tmp_path / bundle.binary("usdb-downloader")
    exe.write_bytes(b"old")
    runtime = tmp_path / "runtime-v2.0.0"
    runtime.mkdir()
    older = tmp_path / bundle.binary("usdb-downloader-v1.0.0")
    older.write_bytes(b"older")
    old_runtime = tmp_path / "runtime-v1.0.0"
    old_runtime.mkdir()
    (old_runtime / bundle.binary("deno")).write_bytes(b"tool")
    digest, _, _ = portable.inventory(old_runtime, older)
    (old_runtime / portable.RUNTIME_MARKER).write_bytes(digest)
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.setattr(portable, "BUNDLE", bundle)
    monkeypatch.setattr(portable, "RUNTIME", runtime)
    monkeypatch.setattr(updates, "version", MagicMock(return_value="2.0.0"))
    return exe


def _files(bundle: Bundle) -> dict[str, bytes]:
    files = {bundle.binary("usdb-downloader"): b"new"}
    for tool in ("deno", "ffmpeg", "ffprobe"):
        files[f"runtime-v3.0.0/{bundle.binary(tool)}"] = b"tool"
    return files


def _archive(bundle: Bundle, *, unsafe: bool = False) -> BytesIO:
    if bundle == WINDOWS:
        return BytesIO(b"setup")
    files = _files(bundle)
    if unsafe:
        files["runtime-v3.0.0/../../song.mp3"] = b"bad"
    data = BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as archive:
        folder = tarfile.TarInfo("runtime-v3.0.0")
        folder.type = tarfile.DIRTYPE
        folder.mode = 0o755
        archive.addfile(folder)
        for name, content in files.items():
            item = tarfile.TarInfo(name)
            item.size = len(content)
            archive.addfile(item, BytesIO(content))
    data.seek(0)
    return data


def _release(data: BytesIO) -> updates.Release:
    digest = hashlib.sha256(data.getvalue()).hexdigest()
    return updates.Release("v3.0.0", f"sha256:{digest}")


@pytest.fixture
def version_check(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    check = MagicMock()
    check.return_value.stdout = b"cli 3.0.0"

    def run(command: list[str | Path], **kwargs: object) -> object:
        if Path(command[0]).name != "usdb-downloader-windows-x64-setup.exe":
            return check(command, **kwargs)
        # Without this option, the setup would change PATH and the uninstaller.
        assert "/PORTABLE=1" in command
        folder = next(str(c)[5:] for c in command if str(c).startswith("/DIR="))
        for name, content in _files(WINDOWS).items():
            file = Path(folder) / name
            file.parent.mkdir(exist_ok=True)
            file.write_bytes(content)
        return MagicMock()

    monkeypatch.setattr(subprocess, "run", run)
    return check


def test_install_keeps_previous_version(
    portable_exe: Path, bundle: Bundle, version_check: MagicMock
) -> None:
    data = _archive(bundle)
    with patch.object(updates, "urlopen", return_value=data) as opened:
        updates.install(_release(data))

    assert opened.call_args.kwargs["timeout"] > 0
    version_check.assert_called_once()
    folder = portable_exe.parent
    assert portable_exe.read_bytes() == b"new"
    assert (folder / bundle.binary("usdb-downloader-v2.0.0")).read_bytes() == b"old"
    assert (folder / "runtime-v2.0.0").is_dir()
    assert (folder / "runtime-v3.0.0" / bundle.binary("deno")).is_file()


@pytest.mark.parametrize(
    ("known", "percents"), [(True, [40, 80, 100]), (False, [None] * 3)]
)
def test_download_reports_progress(
    tmp_path: Path, known: bool, percents: list[float | None]
) -> None:
    data = bytes(5 * 512 * 1024)
    response = MagicMock(length=len(data) if known else None)
    response.__enter__.return_value = response
    response.read.side_effect = BytesIO(data).read
    report = MagicMock()
    with patch.object(updates, "urlopen", return_value=response):
        updates.download_verified(
            "https://example.invalid",
            tmp_path / "archive",
            f"sha256:{hashlib.sha256(data).hexdigest()}",
            report,
        )
    assert report.call_args_list == [
        call("Downloading", percent) for percent in percents
    ]


def test_install_reports_unpacking_after_the_download(
    portable_exe: Path, bundle: Bundle, version_check: MagicMock
) -> None:
    data = _archive(bundle)
    response = MagicMock(length=len(data.getvalue()))
    response.__enter__.return_value = response
    response.read.side_effect = data.read
    report = MagicMock()
    with patch.object(updates, "urlopen", return_value=response):
        updates.install(_release(data), report)
    version_check.assert_called_once()
    assert portable_exe.read_bytes() == b"new"
    assert report.call_args_list == [call("Downloading", 100), call("Unpacking", None)]


def test_install_removes_only_older_versions(
    portable_exe: Path, bundle: Bundle, version_check: MagicMock
) -> None:
    folder = portable_exe.parent
    unrelated = folder / "runtime-v1.2.3"
    unrelated.mkdir()
    (unrelated / "song.txt").write_text("keep")
    for name in (
        "runtime-v10.0.0",
        "runtime-v1.0.0-backup",
        "runtime-v1",
        "1.0.0",
        "songs",
    ):
        (folder / name).mkdir()
    data = _archive(bundle)
    with patch.object(updates, "urlopen", return_value=data):
        updates.install(_release(data))

    version_check.assert_called_once()
    assert (unrelated / "song.txt").read_text() == "keep"
    assert {path.name for path in folder.iterdir()} == {
        unrelated.name,
        bundle.binary("usdb-downloader"),
        "runtime-v3.0.0",
        bundle.binary("usdb-downloader-v2.0.0"),
        "runtime-v2.0.0",
        "runtime-v10.0.0",
        "runtime-v1.0.0-backup",
        "runtime-v1",
        "1.0.0",
        "songs",
    }


@pytest.mark.parametrize("change", ["added", "modified", "replaced", "unverified"])
def test_cleanup_preserves_changed_version(
    portable_exe: Path, bundle: Bundle, change: str
) -> None:
    folder = portable_exe.parent
    runtime = folder / "runtime-v1.0.0"
    exe = folder / bundle.binary("usdb-downloader-v1.0.0")
    tool = runtime / bundle.binary("deno")
    paths = {
        "added": runtime / "song.txt",
        "modified": tool,
        "replaced": exe,
        "unverified": runtime / portable.RUNTIME_MARKER,
    }
    personal = paths[change]
    personal.write_bytes(b"mine")
    updates._remove_older(folder, "2.0.0")
    assert personal.read_bytes() == b"mine"
    assert exe.is_file()
    assert tool.is_file()


@pytest.mark.parametrize("change", ["none", "added", "modified", "replaced"])
def test_retry_partial_cleanup(
    portable_exe: Path, bundle: Bundle, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    folder = portable_exe.parent
    runtime = folder / "runtime-v1.0.0"
    exe = folder / bundle.binary("usdb-downloader-v1.0.0")
    tool = runtime / bundle.binary("deno")
    unlink = Path.unlink

    def locked(path: Path, missing_ok: bool = False) -> None:
        if path == tool:
            raise PermissionError
        unlink(path, missing_ok)

    with monkeypatch.context() as patcher:
        patcher.setattr(Path, "unlink", locked)
        updates._remove_older(folder, "2.0.0")
    assert not exe.exists()
    assert tool.is_file()
    assert (runtime / portable.RUNTIME_MARKER).is_file()

    if change == "none":
        updates._remove_older(folder, "2.0.0")
        assert not runtime.exists()
    else:
        personal = {"added": runtime / "song.txt", "modified": tool, "replaced": exe}
        personal[change].write_bytes(b"mine")
        updates._remove_older(folder, "2.0.0")
        assert personal[change].read_bytes() == b"mine"
        assert tool.is_file()


def test_retry_cleanup_after_directory_removal_fails(
    portable_exe: Path, bundle: Bundle
) -> None:
    folder = portable_exe.parent
    runtime = folder / "runtime-v1.0.0"
    exe = folder / bundle.binary("usdb-downloader-v1.0.0")
    (runtime / "licenses").mkdir()
    checksums, _, _ = portable.inventory(runtime, exe)
    marker = runtime / portable.RUNTIME_MARKER
    marker.write_bytes(checksums)

    with patch.object(Path, "rmdir", side_effect=PermissionError):
        updates._remove_older(folder, "2.0.0")
    assert marker.read_bytes() == checksums
    assert not (runtime / bundle.binary("deno")).exists()
    updates._remove_older(folder, "2.0.0")
    assert not runtime.exists()


def test_older_version_in_use_stays_complete(
    portable_exe: Path,
    bundle: Bundle,
    version_check: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder = portable_exe.parent
    in_use = folder / bundle.binary("usdb-downloader-v1.0.0")
    unlink = Path.unlink

    def locked(path: Path, missing_ok: bool = False) -> None:
        if path == in_use:
            raise PermissionError
        unlink(path, missing_ok)

    monkeypatch.setattr(Path, "unlink", locked)
    other = folder / bundle.binary("usdb-downloader-v1.5.0")
    other.touch()
    runtime = folder / "runtime-v1.5.0"
    runtime.mkdir()
    digest, _, _ = portable.inventory(runtime, other)
    (runtime / portable.RUNTIME_MARKER).write_bytes(digest)
    data = _archive(bundle)
    with patch.object(updates, "urlopen", return_value=data):
        updates.install(_release(data))

    version_check.assert_called_once()
    assert portable_exe.read_bytes() == b"new"
    assert in_use.is_file()
    assert (folder / "runtime-v1.0.0" / bundle.binary("deno")).is_file()
    assert not (folder / "runtime-v1.5.0").exists()


@pytest.mark.skipif(os.name == "nt", reason="Windows locks the executable")
def test_running_copy_keeps_runtime_until_exit(
    portable_exe: Path, bundle: Bundle
) -> None:
    folder = portable_exe.parent
    runtime = folder / "runtime-v1.0.0"
    exe = folder / bundle.binary("usdb-downloader-v1.0.0")
    with portable.runtime_lock(runtime):
        updates._remove_older(folder, "2.0.0")
        assert exe.is_file()
        assert (runtime / bundle.binary("deno")).is_file()
    updates._remove_older(folder, "2.0.0")
    assert not exe.exists()
    assert not runtime.exists()


def test_cleanup_failure_does_not_fail_install(
    portable_exe: Path, bundle: Bundle, version_check: MagicMock
) -> None:
    data = _archive(bundle)
    with (
        patch.object(updates, "urlopen", return_value=data),
        patch.object(updates, "_remove_older", side_effect=PermissionError),
    ):
        updates.install(_release(data))
    version_check.assert_called_once()
    assert portable_exe.read_bytes() == b"new"


def test_settings_failure_does_not_fail_install(
    portable_exe: Path, bundle: Bundle, version_check: MagicMock
) -> None:
    data = _archive(bundle)
    with (
        patch.object(updates, "urlopen", return_value=data),
        patch.object(updates, "_show_version", side_effect=PermissionError) as show,
    ):
        updates.install(_release(data))
    version_check.assert_called_once()
    show.assert_called_once_with(portable_exe.parent, "3.0.0")
    assert portable_exe.read_bytes() == b"new"


@pytest.mark.parametrize("problem", ["checksum", "oversized", "unsafe", "version"])
def test_invalid_update_leaves_installation_unchanged(
    portable_exe: Path,
    bundle: Bundle,
    version_check: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    problem: str,
) -> None:
    if bundle == WINDOWS and problem == "unsafe":
        pytest.skip("The setup only writes inside its folder")
    folder = portable_exe.parent
    song = folder / "song.mp3"
    song.write_bytes(b"song")
    before = set(folder.iterdir())
    data = _archive(bundle, unsafe=problem == "unsafe")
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
    assert portable_exe.read_bytes() == b"old"
    assert song.read_bytes() == b"song"


@pytest.mark.parametrize("interrupt_after", ["runtime", "backup", "install"])
def test_interrupted_update_keeps_a_working_installation(
    portable_exe: Path,
    bundle: Bundle,
    version_check: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    interrupt_after: str,
) -> None:
    folder = portable_exe.parent
    before = set(folder.iterdir())
    backup = folder / bundle.binary("usdb-downloader-v2.0.0")
    runtime = folder / "runtime-v3.0.0"
    interrupt_at = {"runtime": runtime, "backup": backup, "install": portable_exe}
    rename = Path.rename

    def interrupt(path: Path, target: Path) -> Path:
        result = rename(path, target)
        if target == interrupt_at[interrupt_after]:
            raise KeyboardInterrupt
        return result

    monkeypatch.setattr(Path, "rename", interrupt)
    data = _archive(bundle)
    with (
        patch.object(updates, "urlopen", return_value=data),
        pytest.raises(KeyboardInterrupt),
    ):
        updates.install(_release(data))

    version_check.assert_called_once()
    if interrupt_after == "install":
        assert portable_exe.read_bytes() == b"new"
        assert backup.read_bytes() == b"old"
        assert (runtime / bundle.binary("deno")).is_file()
        assert (folder / "runtime-v2.0.0").is_dir()
    else:
        assert portable_exe.read_bytes() == b"old"
        assert set(folder.iterdir()) == before


def test_backup_created_during_download_is_preserved(
    portable_exe: Path, bundle: Bundle, version_check: MagicMock
) -> None:
    backup = portable_exe.with_name(bundle.binary("usdb-downloader-v2.0.0"))

    def create_backup(*args: object, **kwargs: object) -> MagicMock:
        backup.write_bytes(b"personal")
        return version_check.return_value

    version_check.side_effect = create_backup
    data = _archive(bundle)
    with (
        patch.object(updates, "urlopen", return_value=data),
        pytest.raises(updates.UpdateError),
    ):
        updates.install(_release(data))
    assert backup.read_bytes() == b"personal"
    assert portable_exe.read_bytes() == b"old"
    assert not (portable_exe.parent / "runtime-v3.0.0").exists()


def test_failed_switch_restores_executable(
    portable_exe: Path,
    bundle: Bundle,
    version_check: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rename = Path.rename

    def fail_switch(path: Path, target: Path) -> Path:
        if path.name == portable_exe.name and target == portable_exe:
            raise PermissionError
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", fail_switch)
    before = set(portable_exe.parent.iterdir())
    data = _archive(bundle)
    with (
        patch.object(updates, "urlopen", return_value=data),
        pytest.raises(PermissionError),
    ):
        updates.install(_release(data))

    version_check.assert_called_once()
    assert portable_exe.read_bytes() == b"old"
    assert set(portable_exe.parent.iterdir()) == before


def test_mac_update_rejects_links_outside_the_folder(tmp_path: Path) -> None:
    archive = tmp_path / MACOS.archive
    with tarfile.open(archive, "w:gz") as tar:
        link = tarfile.TarInfo("runtime-v3.0.0/songs")
        link.type = tarfile.SYMTYPE
        link.linkname = "../../songs"
        tar.addfile(link)
    stage = tmp_path / "stage"
    stage.mkdir()
    with (
        patch.object(portable, "BUNDLE", MACOS),
        pytest.raises(updates.UpdateError),
    ):
        updates._unpack(archive, stage, "v3.0.0")
    assert not (stage / "runtime-v3.0.0/songs").is_symlink()


def test_source_install_is_not_updated_in_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(portable, "RUNTIME", None)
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
        assert "original installation" in console.update_status.call_args.args[0]
        console.confirm_update.assert_not_called()
        install.assert_not_called()
