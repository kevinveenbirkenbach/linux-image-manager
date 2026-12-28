import getpass
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from lim.core import runner
from lim.image.initramfs.update import remote_target
from lim.image.initramfs.update.remote_target import Connection
from lim.image.security import hostkeys, remote_unlock
from tests.e2e import _ssh_harness

ADDRESS = "127.0.0.1"
ALIASES = (hostkeys.host_key_alias("pi"), hostkeys.system_host_key_alias("pi"))

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(
        None in (_ssh_harness.SSHD, _ssh_harness.SSH, _ssh_harness.SSH_KEYGEN),
        reason="needs sshd, ssh and ssh-keygen",
    ),
]


def _run(argv):
    environment = {"HOME": os.environ["HOME"], "PATH": os.environ["PATH"]}
    return _ssh_harness.deliver(argv, environment, "")


@pytest.fixture
def connect(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    key = tmp_path / "client_key"
    server = _ssh_harness.FakeInitramfs(
        tmp_path / "server", _ssh_harness.keygen(key, "ed25519"), "debian"
    )
    server.config.write_text(server.config.read_text().partition("ForceCommand")[0])
    config = tmp_path / "config"
    with server, tempfile.TemporaryDirectory() as folder:
        shared = f"ControlMaster auto\nControlPersist 60\nControlPath {folder}/s\n"
        config.write_text(f"{shared}VerifyHostKeyDNS yes\n")

        def connect(argv):
            return _run(_ssh_harness.hermetic(argv, server.port, key, str(config)))

        accepted = ["-o", "StrictHostKeyChecking=no", "-o", f"UserKnownHostsFile={tmp_path}/any"]
        assert connect(["ssh", *accepted, f"root@{ADDRESS}", "true"]).returncode == 0
        assert Path(folder, "s").is_socket()
        yield connect, server.host_public_key
        subprocess.run(["ssh", "-F", str(config), "-O", "exit", ADDRESS], check=True)


def _commands(tmp_path, pinned):
    known_hosts = hostkeys.known_hosts_path(tmp_path)
    known_hosts.parent.mkdir(parents=True)
    known_hosts.write_text("".join(f"{alias} {pinned}\n" for alias in ALIASES))
    connection = Connection("pi", ADDRESS, getpass.getuser(), known_hosts, [])
    return (
        remote_unlock.build_unlock_argv(ADDRESS, "", "true", ALIASES[0]),
        remote_target.ssh_argv(connection, ["true"], tty=False),
    )


def test_an_open_connection_never_stands_in_for_the_pinned_key(tmp_path, connect):
    ssh, _ = connect
    another = _ssh_harness.keygen(tmp_path / "another", "ecdsa")
    for argv in _commands(tmp_path, another):
        refused = ssh(argv)
        assert refused.returncode == runner.SSH_FAILED
        assert "REMOTE HOST IDENTIFICATION HAS CHANGED" in refused.stderr


def test_the_pinned_key_connects_beside_an_open_connection(tmp_path, connect):
    ssh, host_public_key = connect
    assert [ssh(argv).returncode for argv in _commands(tmp_path, host_public_key)] == [0, 0]


def test_no_command_in_the_ssh_settings_stands_in_for_the_pinned_key(tmp_path, connect):
    ssh, host_public_key = connect
    offered = tmp_path / "offered"
    offered.write_text("".join(f"{alias} {host_public_key}\n" for alias in ALIASES))
    with (tmp_path / "config").open("a") as config:
        config.write(f"KnownHostsCommand {shutil.which('cat')} {offered}\n")
    another = _ssh_harness.keygen(tmp_path / "another", "ecdsa")
    codes = [ssh(argv).returncode for argv in _commands(tmp_path, another)]
    assert codes == [runner.SSH_FAILED] * 2


def test_no_answer_of_a_name_server_stands_in_for_the_pinned_key(tmp_path):
    config = tmp_path / "config"
    config.write_text("VerifyHostKeyDNS yes\n")
    for argv in _commands(tmp_path, "ssh-ed25519 AAAA"):
        shown = _run([_ssh_harness.SSH, "-G", "-F", str(config), *argv[1:]]).stdout
        assert "verifyhostkeydns false" in shown.splitlines()
