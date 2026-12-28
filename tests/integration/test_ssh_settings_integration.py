import getpass
import subprocess

import pytest

from lim.image.initramfs.update import remote_target
from lim.image.initramfs.update.remote_target import Connection
from lim.image.security import hostkeys, remote_unlock
from tests.e2e import _ssh_harness
from tests.e2e._ssh_harness import UNLOCK_PHRASE

ADDRESS = "127.0.0.1"
ALIAS = hostkeys.host_key_alias("pi")
SYSTEM_ALIAS = hostkeys.system_host_key_alias("pi")

pytestmark = pytest.mark.e2e
needs_sshd = pytest.mark.skipif(
    None in (_ssh_harness.SSHD, _ssh_harness.SSH_KEYGEN), reason="needs sshd and ssh-keygen"
)


def _shown(config, *arguments):
    shown = subprocess.run(
        ["ssh", "-G", "-F", str(config), *arguments], capture_output=True, text=True, check=True
    ).stdout
    return dict(line.split(" ", 1) for line in shown.splitlines())


def _settings(tmp_path, own_config):
    config = tmp_path / "config"
    config.write_text(own_config)
    connection = Connection("pi", "pi.lan", "op", tmp_path / "known_hosts", [])
    return _shown(config, *remote_target.ssh_argv(connection, ["true"], tty=True)[1:])


def test_a_connection_that_falls_silent_ends_by_itself(tmp_path):
    assert int(_settings(tmp_path, "")["serveraliveinterval"]) > 0


def test_ssh_never_rewrites_the_pins_that_a_run_compares(tmp_path):
    assert _settings(tmp_path, "UpdateHostKeys yes\n")["updatehostkeys"] == "false"


def test_ssh_reads_a_key_path_with_a_space_as_one_path(tmp_path):
    key, config = tmp_path / "my keys/id", tmp_path / "config"
    config.write_text(hostkeys.config_block(ALIAS, "x.onion", str(key), tmp_path / "kh"))
    assert _shown(config, ALIAS)["identityfile"] == str(key)
    assert _shown(config, "another.host")["hostname"] == "another.host"


@pytest.fixture(params=["my home", 'a"b\\\\c', "100%d"])
def odd_home(tmp_path, monkeypatch, request):
    home = tmp_path / request.param
    hostkeys.known_hosts_path(home).parent.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    return home


@pytest.fixture
def server(tmp_path, odd_home):
    client_key = _ssh_harness.keygen(odd_home / "id", "ed25519")
    with _ssh_harness.FakeInitramfs(tmp_path / "server", client_key, "arch") as server:
        hostkeys.known_hosts_path(odd_home).write_text(
            f"{ALIAS} {server.host_public_key}\n{SYSTEM_ALIAS} {server.host_public_key}\n"
        )
        yield server


def _reaches(server, argv, home):
    server.received.unlink(missing_ok=True)
    _ssh_harness.deliver(argv, {"HOME": str(home)}, f"{UNLOCK_PHRASE}\n")
    return server.passphrase_received() == UNLOCK_PHRASE


@needs_sshd
def test_the_saved_ssh_config_finds_the_key_and_the_pins_of_an_odd_home(tmp_path, odd_home, server):
    config, known_hosts = tmp_path / "config", hostkeys.known_hosts_path(odd_home)
    config.write_text(hostkeys.config_block(ALIAS, ADDRESS, str(odd_home / "id"), known_hosts))
    login = ["-p", str(server.port), "-l", getpass.getuser()]
    assert _reaches(server, [_ssh_harness.SSH, "-F", str(config), *login, ALIAS], odd_home)


@needs_sshd
def test_both_remote_commands_find_the_pins_of_an_odd_home(tmp_path, odd_home, server):
    key = tmp_path / "id"
    (odd_home / "id").rename(key)
    known_hosts = hostkeys.known_hosts_path(odd_home)
    connection = Connection("pi", ADDRESS, getpass.getuser(), known_hosts, [])
    for argv in (
        remote_unlock.build_unlock_argv(ADDRESS, "", "", ALIAS),
        remote_target.ssh_argv(connection, ["true"], tty=False),
    ):
        hermetic = _ssh_harness.hermetic(argv, server.port, key, "/dev/null")
        assert _reaches(server, hermetic, odd_home)
