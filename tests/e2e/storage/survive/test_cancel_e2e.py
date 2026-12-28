import contextlib
import os
import pty
import re
import signal
import subprocess
import sys
import tempfile
import termios
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from lim.core import luks
from lim.core.errors import LimError
from lim.image import backup
from lim.storage import encrypt, raid1, single_drive
from tests.e2e._dialog import MAIN_PATH, Step, _await_marker, _Transcript
from tests.e2e.storage import _blockdev
from tests.e2e.storage._dialogue import lim_env

pytestmark = _blockdev.BOOT_STORAGE

OLD_CONTENT = b"old content " * (_blockdev.MIB // 12)
WAIT_SECONDS = 120


def _name(drive: _blockdev.Drive) -> str:
    return drive.device.name


def test_single_boot_stopped_at_any_step_leaves_no_trace(single, say, state, stopper):
    drive = single("drive")
    before = state([drive], [drive.partition_path])

    def register() -> None:
        say(_name(drive))
        single_drive.mount_on_boot()

    def check(step: str) -> None:
        assert state([drive], [drive.partition_path]) == before, step

    seen = stopper.every_stop(register, check)

    assert any("luksAddKey" in step for step in seen)
    assert _blockdev.key_slots(drive.partition_path) == 2


def test_raid1_boot_stopped_at_any_step_leaves_no_trace(pair, say, state, stopper):
    paths = [member.device.path for member in pair]
    before = state(pair, paths)

    def register() -> None:
        say(*map(_name, pair))
        raid1.mount_on_boot()

    def check(step: str) -> None:
        assert state(pair, paths) == before, step

    stopper.every_stop(register, check)

    assert [_blockdev.key_slots(path) for path in paths] == [2, 2]


def test_mount_stopped_at_any_step_closes_the_drive_again(single, say, state, stopper):
    drive = single("drive")
    before = state([drive], [drive.partition_path])

    def mount() -> None:
        say(_name(drive))
        single_drive.mount()

    def check(step: str) -> None:
        assert state([drive], [drive.partition_path]) == before, step

    stopper.every_stop(mount, check)

    folder = _blockdev.MEDIA / _blockdev.lasting_name(drive.partition_path)
    assert os.path.ismount(folder)


def _run_what_lim_names(said: str) -> None:
    left = [line for line in said.splitlines() if "Left behind: " in line]
    for command in re.findall(r'"([^"]+)"', " ".join(left)):
        _blockdev.run(["bash", "-c", command], stdin_text=None)


def _assert_free(drives: list[_blockdev.Drive], step: str) -> None:
    paths = [path for drive in drives for path in _blockdev.nodes(drive)]
    assert not any(_blockdev.mappings(drive) for drive in drives), step
    assert not any(luks.is_luks(path) for path in paths), step
    assert not list(Path(tempfile.gettempdir()).glob("lim-mount-*")), step


def _refill(drives: list[_blockdev.Drive]) -> None:
    for drive in drives:
        _blockdev.overwrite_head(drive.device.path, OLD_CONTENT)


def _assert_said_whose_content_is_gone(drives: list[_blockdev.Drive], step: str, said: str) -> None:
    for drive in drives:
        kept = _blockdev.head(drive.device.path).startswith(OLD_CONTENT)
        assert kept != (f"{drive.device.path}, {encrypt.HALF_DONE}" in said), step


def _finish_with_mount(drives: list[_blockdev.Drive], say, step: str) -> None:
    for drive in drives[:-1]:
        say(_name(drive))
        with pytest.raises(LimError, match="1 of 2 disks"):
            single_drive.mount()
    say(_name(drives[-1]))
    single_drive.mount()
    folder = Path(_blockdev.mounts_of(_blockdev.mappings(drives[0])[0])[0])
    assert folder.parent == _blockdev.MEDIA, step
    assert folder.stat().st_mode & 0o777 == 0o700, step
    say(_name(drives[0]))
    single_drive.umount()
    for path in [path for drive in drives for path in reversed(_blockdev.nodes(drive))]:
        _blockdev.run(["wipefs", "--all", "--force", path], stdin_text=None)


@pytest.fixture(params=[1, 2], ids=["single", "raid1"])
def used_drives(drives, tmp_path, request):
    members = [
        drives(_blockdev.sparse(tmp_path / f"{number}.img", 320), partscan=True)
        for number in range(request.param)
    ]
    _refill(members)
    return members


def test_a_stopped_set_up_says_what_is_left_and_can_run_again(used_drives, say, stopper, capsys):
    names = [_name(drive) for drive in used_drives]
    command = single_drive.setup if len(names) == 1 else raid1.setup

    def set_up() -> None:
        capsys.readouterr()
        say(*names, *names, "")
        command()

    def check(step: str) -> None:
        said = capsys.readouterr().out
        made = any("mkfs.btrfs" in earlier for earlier in stopper.seen[: stopper.stop_at + 1])
        kept = 'mount it with "lim --type mount"' in said
        assert kept == made or stopper.fails, step
        stopper.stop_at = -1
        if kept:
            _finish_with_mount(used_drives, say, step)
        else:
            _assert_said_whose_content_is_gone(used_drives, step, said)
            _run_what_lim_names(said)
        _assert_free(used_drives, step)
        _refill(used_drives)

    stopper.every_stop(set_up, check)

    assert _blockdev.mappings(used_drives[0])


def test_a_stopped_backup_leaves_no_image(drives, say, stopper, capsys, tmp_path):
    drive = drives(_blockdev.sparse(tmp_path / "drive.img", 8), partscan=False)
    folder = tmp_path / "images"
    folder.mkdir()

    def run() -> None:
        capsys.readouterr()
        say(_name(drive), str(folder / "backup"), "")
        backup.run_backup()

    def check(step: str) -> None:
        finished = step == "sync" or (step.startswith("ln ") and not stopper.fails)
        assert [path.name for path in folder.iterdir()] == ["backup.img"] * finished, step
        said = capsys.readouterr().out
        assert (f"the complete backup {folder / 'backup.img'}" in said) == finished, step
        (folder / "backup.img").unlink(missing_ok=True)

    stopper.every_stop(run, check)

    assert _blockdev.sha256(folder / "backup.img") == _blockdev.sha256(tmp_path / "drive.img")


def test_a_stopped_restore_says_that_the_drive_is_incomplete(
    drives, say, stopper, capsys, tmp_path
):
    drive = drives(_blockdev.sparse(tmp_path / "drive.img", 8), partscan=False)
    image = _blockdev.sparse(tmp_path / "backup.img", 8)

    def run() -> None:
        capsys.readouterr()
        say(_name(drive), str(image), _name(drive))
        backup.run_restore()

    def check(step: str) -> None:
        said = capsys.readouterr().out
        assert ("which may hold only a part of the backup" in said) == step.startswith("dd "), step

    stopper.every_stop(run, check)


@contextlib.contextmanager
def _single_boot_on_a_terminal(tmp_path: Path) -> Iterator[tuple[subprocess.Popen, int]]:
    terminal, stdin = pty.openpty()
    process = subprocess.Popen(
        [sys.executable, str(MAIN_PATH), "--type", "single-boot", "--auto-confirm"],
        stdin=stdin,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=lim_env(tmp_path),
        start_new_session=True,
    )
    os.close(stdin)
    try:
        yield process, terminal
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        os.close(terminal)


def _await_hidden_input(terminal: int, deadline: float) -> None:
    while termios.tcgetattr(terminal)[3] & termios.ECHO:
        assert time.monotonic() < deadline, "cryptsetup never hid the passphrase"
        time.sleep(0.01)


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
@pytest.mark.parametrize("passphrase", ["", f"{_blockdev.THROWAWAY_LUKS_PHRASE}\n"])
def test_a_signal_while_the_key_is_added_leaves_no_trace(
    single, state, tmp_path, number, passphrase
):
    drive = single("drive")
    before = state([drive], [drive.partition_path])
    with _single_boot_on_a_terminal(tmp_path) as (process, terminal):
        transcript = _Transcript(process.stdout.fileno())
        deadline = time.monotonic() + WAIT_SECONDS
        asked = _await_marker(process, transcript, Step("its device name", ""), 0, deadline)
        os.write(terminal, f"{_name(drive)}\n".encode())
        marker = Step("Enter any existing passphrase", "")
        _await_marker(process, transcript, marker, asked, deadline)
        _await_hidden_input(terminal, deadline)
        os.write(terminal, passphrase.encode())
        time.sleep(0.5)

        os.killpg(process.pid, number)

        assert process.wait(WAIT_SECONDS) != 0
    assert state([drive], [drive.partition_path]) == before, transcript.text()
