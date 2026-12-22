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
    "    sys.stdin.read()\n"
)


@pytest.mark.parametrize("ending", [signal.SIGHUP, signal.SIGTERM])
def test_pacman_gives_the_lock_back_when_the_session_ends(tmp_path, ending):
    lock = tmp_path / "var/lib/pacman/db.lck"
    lock.parent.mkdir(parents=True)
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLD_PACMAN, str(tmp_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    assert holder.stdout.readline() == b"held\n"
    holder.send_signal(ending)
    holder.communicate()
    assert holder.returncode == -ending
    assert not lock.exists()


@pytest.mark.parametrize("adapter", [apt, pacman])
def test_a_root_without_a_package_database_needs_no_lock(tmp_path, adapter):
    with adapter.exclusive(tmp_path):
        pass
    assert list(tmp_path.iterdir()) == []
