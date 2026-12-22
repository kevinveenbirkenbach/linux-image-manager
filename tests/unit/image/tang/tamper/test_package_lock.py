import signal
import subprocess
import sys

import pytest

from lim.core.errors import LimError
from lim.image.security.tamper import apt, pacman
from tests.unit.image.tang.tamper.conftest import could_lock, lock_holder


def test_apt_keeps_other_package_runs_out_while_it_holds_the_lock(tmp_path):
    lock = tmp_path / "var/lib/dpkg/lock-frontend"
    lock.parent.mkdir(parents=True)
    with apt.exclusive(tmp_path):
        assert not could_lock(lock)
    assert could_lock(lock)


def test_apt_refuses_while_another_process_holds_the_lock(tmp_path):
    lock = tmp_path / "var/lib/dpkg/lock-frontend"
    lock.parent.mkdir(parents=True)
    holder = lock_holder(lock)
    try:
        assert holder.stdout.readline() == b"held\n"
        with pytest.raises(LimError, match="package transaction"), apt.exclusive(tmp_path):
            pass
    finally:
        holder.communicate(b"")
    with apt.exclusive(tmp_path):
        pass


def test_pacman_holds_its_database_lock_and_gives_it_back(tmp_path):
    lock = tmp_path / "var/lib/pacman/db.lck"
    lock.parent.mkdir(parents=True)
    with pacman.exclusive(tmp_path):
        assert lock.exists()
    assert not lock.exists()


def test_pacman_gives_the_lock_back_when_the_update_fails(tmp_path):
    lock = tmp_path / "var/lib/pacman/db.lck"
    lock.parent.mkdir(parents=True)
    with pytest.raises(LimError, match="rebuild failed"), pacman.exclusive(tmp_path):
        raise LimError("rebuild failed")
    assert not lock.exists()


def test_pacman_refuses_a_lock_of_another_run_and_leaves_it(tmp_path):
    lock = tmp_path / "var/lib/pacman/db.lck"
    lock.parent.mkdir(parents=True)
    lock.touch()
    with pytest.raises(LimError, match="package transaction"), pacman.exclusive(tmp_path):
        pass
    assert lock.exists()


HOLD_PACMAN = (
    "import sys\n"
    "from pathlib import Path\n"
    "from lim.image.security.tamper import pacman\n"
    "with pacman.exclusive(Path(sys.argv[1])):\n"
    "    print('held', flush=True)\n"
    "    sys.stdin.readline()\n"
    "    print('still held', flush=True)\n"
    "    sys.stdin.read()\n"
)


IGNORE_HANGUP = "import signal\nsignal.signal(signal.SIGHUP, signal.SIG_IGN)\n"


def _pacman_holder(root, script):
    holder = subprocess.Popen(
        [sys.executable, "-c", script, str(root)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    assert holder.stdout.readline() == b"held\n"
    return holder


def test_pacman_gives_the_lock_back_when_the_session_hangs_up(tmp_path):
    lock = tmp_path / "var/lib/pacman/db.lck"
    lock.parent.mkdir(parents=True)
    holder = _pacman_holder(tmp_path, HOLD_PACMAN)
    holder.send_signal(signal.SIGHUP)
    holder.communicate()
    assert holder.returncode == -signal.SIGHUP
    assert not lock.exists()


def test_a_run_that_ignores_the_hangup_goes_on_and_keeps_the_lock(tmp_path):
    lock = tmp_path / "var/lib/pacman/db.lck"
    lock.parent.mkdir(parents=True)
    holder = _pacman_holder(tmp_path, IGNORE_HANGUP + HOLD_PACMAN)
    holder.send_signal(signal.SIGHUP)
    holder.stdin.write(b"go on\n")
    holder.stdin.flush()
    assert holder.stdout.readline() == b"still held\n"
    assert lock.exists()
    holder.communicate()
    assert holder.returncode == 0
    assert not lock.exists()


@pytest.mark.parametrize("adapter", [apt, pacman])
def test_a_root_without_a_package_database_needs_no_lock(tmp_path, adapter):
    with adapter.exclusive(tmp_path):
        pass
    assert list(tmp_path.iterdir()) == []
