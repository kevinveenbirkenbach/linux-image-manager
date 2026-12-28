import getpass
import os
import signal
import socket
import subprocess
import time
from pathlib import Path

import pytest

from lim.core import ui
from lim.image.initramfs.update import remote_target
from lim.image.initramfs.update.remote_target import Connection
from lim.image.security import hostkeys
from tests.e2e import _ssh_harness
from tests.e2e.fixtures import remote_operator

FIXTURES = Path(__file__).parent / "fixtures"
UPDATE = FIXTURES / "quiet-update.sh"
PATIENCE = 20

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(
        None in (_ssh_harness.SSHD, _ssh_harness.SSH, _ssh_harness.SSH_KEYGEN),
        reason="needs sshd, ssh and ssh-keygen",
    ),
]


@pytest.fixture(autouse=True)
def no_terminal(monkeypatch):
    monkeypatch.setattr(ui, "at_a_terminal", lambda: False)


@pytest.fixture
def target(tmp_path):
    client_key = _ssh_harness.keygen(tmp_path / "client_key", "ed25519")
    server = _ssh_harness.FakeInitramfs(tmp_path / "server", client_key, "debian")
    settings = server.config.read_text().partition("ForceCommand")[0]
    programs = f'SetEnv "PATH={FIXTURES / "programs"}:{os.defpath}"\n'
    server.config.write_text(settings + programs)
    known_hosts = tmp_path / "known_hosts"
    known_hosts.write_text(f"{hostkeys.system_host_key_alias('pi')} {server.host_public_key}\n")
    with server:
        yield server


def _ssh(tmp_path, port, command, *, tty):
    connection = Connection("pi", "127.0.0.1", getpass.getuser(), tmp_path / "known_hosts", [])
    return remote_operator.with_options(
        remote_target.ssh_argv(connection, command, tty=tty),
        ["-p", str(port), *remote_operator.login_options(tmp_path / "client_key")],
    )


def _wait_for(path):
    deadline = time.monotonic() + PATIENCE
    while not (path.is_file() and path.read_text()):
        assert time.monotonic() < deadline, f"{path} never came"
        time.sleep(0.05)
    return path.read_text().strip()


@pytest.mark.parametrize("greeting", [b"", b"SSH-2.0-"], ids=["nothing", "half a greeting"])
def test_a_target_that_falls_silent_before_the_login_ends_the_run(tmp_path, monkeypatch, greeting):
    monkeypatch.setattr(remote_target, "CONNECT_SECONDS", 1)
    with socket.create_server(("127.0.0.1", 0)) as server:
        server.settimeout(PATIENCE)
        argv = _ssh(tmp_path, server.getsockname()[1], ["true"], tty=False)
        with subprocess.Popen(argv, stderr=subprocess.PIPE, text=True) as ssh:
            silent, _ = server.accept()
            with silent:
                silent.sendall(greeting)
                try:
                    _, error = ssh.communicate(timeout=PATIENCE)
                finally:
                    ssh.kill()
    assert ssh.returncode == 255
    assert "timed out" in error


def _ancestors(pid, end):
    found = []
    while (pid := int(Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[1])) != end:
        found.append(pid)
    return found


def _signal(pids, number):
    for pid in pids:
        os.kill(pid, number)


def test_a_target_that_falls_silent_during_the_update_ends_as_soon_as_a_connect_would(
    tmp_path, target, monkeypatch
):
    intervals = remote_target.CONNECT_SECONDS / remote_target.ALIVE_SECONDS
    monkeypatch.setattr(remote_target, "ALIVE_SECONDS", 4)
    command = ["sh", str(UPDATE), str(tmp_path), str(2 * PATIENCE)]
    argv = _ssh(tmp_path, target.port, command, tty=False)
    with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True) as ssh:
        update = int(_wait_for(tmp_path / "started"))
        session = _ancestors(update, target.process.pid)
        _signal(session, signal.SIGSTOP)
        silent = time.monotonic()
        try:
            _, error = ssh.communicate(timeout=PATIENCE)
        finally:
            _signal([update, *session], signal.SIGKILL)
            ssh.kill()
    assert time.monotonic() - silent < (intervals + 0.5) * remote_target.ALIVE_SECONDS
    assert ssh.returncode == 255
    assert "not responding" in error


def test_a_long_quiet_update_on_a_living_target_is_not_cut_off(tmp_path, target, monkeypatch):
    monkeypatch.setattr(remote_target, "ALIVE_SECONDS", 2)
    longer = remote_target.ALIVE_SECONDS * (remote_target.ALIVE_MISSES + 2)
    command = ["sh", str(UPDATE), str(tmp_path), str(longer)]
    argv = _ssh(tmp_path, target.port, command, tty=True)
    done = subprocess.run(argv, stdin=subprocess.DEVNULL, timeout=PATIENCE, check=False)
    assert done.returncode == 0
    assert _wait_for(tmp_path / "end") == "complete"


def test_without_a_terminal_a_broken_connection_still_reaches_the_update(tmp_path, target):
    command = ["sh", str(UPDATE), str(tmp_path), str(2 * PATIENCE)]
    argv = _ssh(tmp_path, target.port, command, tty=True)
    with subprocess.Popen(argv, stdin=subprocess.DEVNULL) as ssh:
        _wait_for(tmp_path / "started")
        ssh.kill()
    assert _wait_for(tmp_path / "end") == "hangup"


def test_without_a_terminal_a_password_that_sudo_needs_ends_the_run(tmp_path, target):
    argv = _ssh(tmp_path, target.port, ["sudo", "true"], tty=True)
    done = subprocess.run(
        argv,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=PATIENCE,
        check=False,
    )
    assert done.returncode == 1
    assert "a password is required" in done.stdout


def test_without_a_terminal_a_question_on_the_target_finds_no_answer(tmp_path, target):
    asks = ["sh", "-c", "read -r _ || echo unanswered"]
    argv = _ssh(tmp_path, target.port, asks, tty=True)
    done = subprocess.run(
        argv, input="typed\n", capture_output=True, text=True, timeout=PATIENCE, check=False
    )
    assert done.stdout.strip() == "unanswered"


def test_without_a_terminal_the_input_of_lim_stays_here(tmp_path, target):
    argv = _ssh(tmp_path, target.port, ["sleep", "1"], tty=True)
    done = subprocess.run(
        argv, input="typed\n", capture_output=True, text=True, timeout=PATIENCE, check=False
    )
    assert (done.returncode, done.stdout) == (0, "")
