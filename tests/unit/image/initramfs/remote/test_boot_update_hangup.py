import os
import pty
import signal
import sys
import time

import pytest

from lim.core.errors import LimError
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.update import backup, register, running
from lim.image.security.tamper import pacman
from tests.unit.image.initramfs._boot_update_image import (
    KEPT_ONION,
    ended_by,
    make_options,
    signal_after,
    signal_before,
    stop_handlers,
    stopped_at_every_line,
)
from tests.unit.image.initramfs.remote._fakes import LOCAL_MODE, RECEIVED_KEY

pytestmark = pytest.mark.usefixtures("quiet_signals")


def _boot_side(watched):
    return watched.current(), watched.stored()


@pytest.fixture
def pacman_lock(watched, monkeypatch):
    monkeypatch.setattr(InitramfsToolsBackend, "package_family", lambda _self: "arch")
    lock = watched.root / "var/lib/pacman/db.lck"
    lock.parent.mkdir(parents=True)
    return lock


def _break_the_rebuild(watched, monkeypatch, end):
    def rebuild(_backend, _root):
        (watched.boot / "initramfs8").write_bytes(b"half written")
        end()

    monkeypatch.setattr(InitramfsToolsBackend, "rebuild_initramfs", rebuild)


def _wait_for_the_hangup():
    os.write(pty.STDOUT_FILENO, b"rebuilding")
    for _ in range(1000):
        time.sleep(0.01)


def _update_in_the_terminal(watched):
    code = 1
    try:
        sys.stdout = os.fdopen(pty.STDOUT_FILENO, "w", buffering=1)
        watched.update()
    except KeyboardInterrupt:
        code = 0
    finally:
        os._exit(code)


def test_a_closed_terminal_restores_the_backup_and_gives_the_lock_back(
    watched, pacman_lock, monkeypatch
):
    before = _boot_side(watched)
    _break_the_rebuild(watched, monkeypatch, _wait_for_the_hangup)
    pid, terminal = pty.fork()
    if pid == 0:
        _update_in_the_terminal(watched)
    shown = b""
    while b"rebuilding" not in shown:
        shown += os.read(terminal, 4096)
    assert pacman_lock.exists()
    os.close(terminal)
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == 0
    assert _boot_side(watched) == before
    assert not pacman_lock.exists()


def test_no_stop_leaves_the_package_lock_behind(watched, pacman_lock):
    def hold():
        with running._package_lock(InitramfsToolsBackend(), watched.root):
            pass

    ends = []
    for ended in stopped_at_every_line(pacman.exclusive.__wrapped__, hold):
        assert not pacman_lock.exists()
        ends.append(ended)
    assert KeyboardInterrupt in ends


def test_a_stop_while_the_lock_is_taken_starts_no_update(watched, pacman_lock, monkeypatch):
    before = _boot_side(watched)
    signal_before(monkeypatch, pacman, "under", signal.SIGINT)
    assert ended_by(watched.update) is KeyboardInterrupt
    assert _boot_side(watched) == before
    assert not watched.backups.exists()
    assert not pacman_lock.exists()


def _stop(number):
    return lambda: os.kill(os.getpid(), number)


def _fail():
    raise LimError("update-initramfs failed")


@pytest.mark.parametrize(
    ("end", "reported"),
    [
        (_stop(signal.SIGHUP), KeyboardInterrupt),
        (_stop(signal.SIGINT), KeyboardInterrupt),
        (_stop(signal.SIGTERM), KeyboardInterrupt),
        (_fail, LimError),
    ],
    ids=["hangup", "ctrl-c", "termination", "failure"],
)
def test_a_signal_during_the_rollback_does_not_stop_it(
    watched, monkeypatch, quiet_signals, end, reported
):
    before = _boot_side(watched)
    _break_the_rebuild(watched, monkeypatch, end)
    signal_before(monkeypatch, backup, "_prune", signal.SIGTERM)
    assert ended_by(watched.update) is reported
    assert _boot_side(watched) == before
    assert stop_handlers() == {quiet_signals}


@pytest.mark.parametrize(
    ("end", "reported"), [(_stop(signal.SIGINT), KeyboardInterrupt), (_fail, LimError)]
)
def test_an_update_that_cannot_name_its_new_keys_is_undone(
    watched, monkeypatch, capsys, end, reported
):
    before = _boot_side(watched)
    monkeypatch.setattr(InitramfsToolsBackend, "host_public_keys", lambda *_args: end())
    assert ended_by(watched.update) is reported
    assert _boot_side(watched) == before
    stopped = reported is KeyboardInterrupt
    assert ("Restored the backup" in capsys.readouterr().out) is stopped


@pytest.mark.usefixtures("received_key")
@pytest.mark.parametrize(
    "case",
    [(signal_after, running, "_serve_rotated_keys"), (signal_before, register, "answer")],
)
def test_a_stop_after_the_last_step_leaves_the_update_and_its_result_complete(
    watched, monkeypatch, fake_runner, capsys, case
):
    stopped, owner, name = case
    signal.signal(signal.SIGINT, signal.default_int_handler)
    monkeypatch.setattr(running, "ROOT", watched.root)
    monkeypatch.setattr(running, "BACKUP_PARENT", watched.backups)
    fake_runner.success_by_fragment["systemctl cat -- ssh.service"] = True
    stopped(monkeypatch, owner, name, signal.SIGINT)
    options = make_options(rotate_host_keys=True, rotate_system_host_keys=True)
    assert ended_by(lambda: running.run_running_system(options, LOCAL_MODE)) is None
    answer = register.answered(capsys.readouterr().out, RECEIVED_KEY)
    assert answer["onion"] == KEPT_ONION
    assert watched.stored() == watched.current()


def test_an_update_that_ignores_the_hangup_finishes(watched, monkeypatch):
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    signal_before(monkeypatch, InitramfsToolsBackend, "rebuild_initramfs", signal.SIGHUP)
    assert ended_by(watched.update) is None
    assert watched.stored() == watched.current()
    assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
