import getpass
import os
import pwd
import subprocess
from unittest import mock

import pytest

from lim.core import runner, ui
from lim.core.device import Device
from lim.core.errors import LimError
from lim.image import wizard
from lim.image.initramfs import get_backend
from lim.image.initramfs.update import remote_target
from lim.image.initramfs.update.remote_target import Connection
from lim.image.plan import ImagePlan
from lim.image.security import hostkeys, remote_unlock
from lim.image.session import ImageSession
from tests.e2e import _ssh_harness
from tests.e2e._ssh_harness import UNLOCK_PHRASE, FakeInitramfs

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(
        None in (_ssh_harness.SSH, _ssh_harness.SSHD, _ssh_harness.SSH_KEYGEN),
        reason="needs ssh, sshd and ssh-keygen",
    ),
]

TARGET = "127.0.0.1"
DISTRIBUTIONS = {"arch": "arch", "debian": "raspios"}


@pytest.fixture
def operator(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    key = tmp_path / "client_key"
    public_key = _ssh_harness.keygen(key, "ed25519")
    owner = pwd.struct_passwd(("op", "x", os.getuid(), os.getgid(), "", str(home), "/bin/sh"))
    monkeypatch.setattr(wizard.pwd, "getpwnam", lambda _name: owner)
    env = {"HOME": str(home), "PATH": os.environ["PATH"]}
    return {"home": home, "key": key, "pub": public_key, "env": env}


def _create_image_record(operator, host_public_key, system):
    answers = wizard._Answers(
        "op", None, operator["key"].with_suffix(".pub"), "pi", "pi", "", "", replace_record=False
    )
    session = ImageSession(Device("sda"))
    session.root_mount_path = operator["home"].parent / "image"
    session.root_partition_uuid = "uuid-pi"
    (session.root_mount_path / "etc/ssh").mkdir(parents=True, exist_ok=True)
    (session.root_mount_path / "etc/ssh/ssh_host_ecdsa_key.pub").write_text(host_public_key)
    plan = ImagePlan(distribution=DISTRIBUTIONS[system])
    backend = type(get_backend(plan.distribution))
    with mock.patch.object(backend, "host_public_keys", return_value=[host_public_key]):
        wizard._save_unlock_record(plan, answers, session, "pi", TARGET)


@pytest.fixture
def unlocking(monkeypatch, operator, answers):
    def unlock_at(port, typed):
        results = []

        def stream(argv, *, with_errors):
            argv = _ssh_harness.hermetic(argv, port, operator["key"], "/dev/null")
            results.append(_ssh_harness.deliver(argv, operator["env"], typed))
            errors = results[-1].stderr if with_errors else ""
            return results[-1].returncode, errors + results[-1].stdout

        monkeypatch.setattr(runner, "stream", stream)
        monkeypatch.setattr(ui, "at_a_terminal", lambda: False)
        answers("1", "")
        try:
            remote_unlock.remote_unlock()
        except LimError:
            return False, results[-1]
        return True, results[-1]

    return unlock_at


@pytest.mark.parametrize("typed", [f"{UNLOCK_PHRASE}\n", f"typo\n{UNLOCK_PHRASE}\n"])
def test_pinned_key_unlocks(tmp_path, operator, unlocking, typed):
    with FakeInitramfs(tmp_path / "real", operator["pub"], "arch") as server:
        _create_image_record(operator, server.host_public_key, "arch")
        unlocked, _ = unlocking(server.port, typed)
        assert unlocked
        assert server.passphrase_received() == UNLOCK_PHRASE


def test_a_debian_device_unlocks(tmp_path, operator, unlocking):
    with FakeInitramfs(tmp_path / "real", operator["pub"], "debian") as server:
        _create_image_record(operator, server.host_public_key, "debian")
        unlocked, _ = unlocking(server.port, f"{UNLOCK_PHRASE}\n")
        assert unlocked
        assert server.passphrase_received() == UNLOCK_PHRASE


@pytest.mark.parametrize("system", ["arch", "debian"])
def test_a_wrong_passphrase_is_no_success(tmp_path, operator, unlocking, system):
    with FakeInitramfs(tmp_path / "real", operator["pub"], system) as server:
        _create_image_record(operator, server.host_public_key, system)
        unlocked, result = unlocking(server.port, "typo\n" * 3)
        assert result.returncode != runner.SSH_FAILED
        assert not unlocked
        assert server.passphrase_received() is None


@pytest.mark.parametrize("system", ["arch", "debian"])
def test_a_connection_that_is_cut_is_no_success(tmp_path, operator, unlocking, system):
    with FakeInitramfs(tmp_path / "real", operator["pub"], system) as server:
        _create_image_record(operator, server.host_public_key, system)
        unlocked, result = unlocking(server.port, "cut the line\n")
        assert result.returncode == runner.SSH_FAILED
        assert not unlocked
        assert server.passphrase_received() is None


@pytest.mark.parametrize("system", ["arch", "debian"])
def test_a_device_that_is_off_is_no_success(tmp_path, operator, unlocking, system):
    with FakeInitramfs(tmp_path / "real", operator["pub"], system) as server:
        _create_image_record(operator, server.host_public_key, system)
    unlocked, result = unlocking(server.port, f"{UNLOCK_PHRASE}\n")
    assert result.returncode == runner.SSH_FAILED
    assert not unlocked


@pytest.mark.parametrize("system", ["arch", "debian"])
def test_impostor_is_refused_before_the_passphrase_prompt(tmp_path, operator, unlocking, system):
    with FakeInitramfs(tmp_path / "real", operator["pub"], system) as real:
        _create_image_record(operator, real.host_public_key, system)
    with FakeInitramfs(tmp_path / "impostor", operator["pub"], system) as impostor:
        unlocked, result = unlocking(impostor.port, f"{UNLOCK_PHRASE}\n")
        assert not unlocked
        assert "REMOTE HOST IDENTIFICATION HAS CHANGED" in result.stderr
        assert impostor.passphrase_received() is None


@pytest.mark.parametrize(
    "folder", ["100%d", "100%x", "100%%", "my keys", 'say "hi"', "it's", "back\\slash"]
)
def test_the_saved_key_logs_in_whatever_its_folder_is_called(tmp_path, monkeypatch, folder):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    key = tmp_path / folder / "id"
    key.parent.mkdir()
    public_key = _ssh_harness.keygen(key, "ed25519")
    with FakeInitramfs(tmp_path / "real", public_key, "arch") as server:
        known_hosts = hostkeys.known_hosts_path(home)
        known_hosts.parent.mkdir(parents=True)
        known_hosts.write_text(f"boot.pi {server.host_public_key}\n")
        ssh, *rest = remote_unlock.build_unlock_argv(TARGET, str(key), "", "boot.pi")
        options = ["-F", "/dev/null", "-p", str(server.port), "-l", getpass.getuser()]
        options += ["-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes"]
        env = {"HOME": str(home), "PATH": os.environ["PATH"]}
        result = _ssh_harness.deliver([ssh, *options, *rest], env, f"{UNLOCK_PHRASE}\n")
        assert server.passphrase_received() == UNLOCK_PHRASE, result.stderr


def test_generated_ssh_config_block_pins_the_key(tmp_path, operator):
    config = str(operator["home"] / hostkeys.SSH_CONFIG_SUBPATH)
    typed = f"{UNLOCK_PHRASE}\n"
    with FakeInitramfs(tmp_path / "real", operator["pub"], "arch") as server:
        _create_image_record(operator, server.host_public_key, "arch")
        argv = _ssh_harness.hermetic(["ssh", "boot.pi"], server.port, operator["key"], config)
        _ssh_harness.deliver(argv, operator["env"], typed)
        assert server.passphrase_received() == UNLOCK_PHRASE
    with FakeInitramfs(tmp_path / "impostor", operator["pub"], "arch") as impostor:
        argv = _ssh_harness.hermetic(["ssh", "boot.pi"], impostor.port, operator["key"], config)
        result = _ssh_harness.deliver(argv, operator["env"], typed)
        assert result.returncode != 0
        assert impostor.passphrase_received() is None


def _effective_config(*arguments):
    printed = subprocess.run(
        [_ssh_harness.SSH, "-G", *arguments], capture_output=True, text=True, check=True
    ).stdout
    return dict(line.split(" ", 1) for line in printed.splitlines())


def _options_of(argv):
    return argv[argv.index("ssh") + 1 : argv.index("--")]


def test_unlock_checks_the_host_key_against_the_pinned_alias_only(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    argv = remote_unlock.build_unlock_argv("a.onion", "", "", "boot.pi")
    config = _effective_config("-F", "/dev/null", *_options_of(argv), "a.onion")
    assert config["hostkeyalias"] == "boot.pi"
    assert config["userknownhostsfile"] == str(tmp_path / hostkeys.KNOWN_HOSTS_SUBPATH)
    assert config["globalknownhostsfile"] == "/dev/null"
    assert config["stricthostkeychecking"] == "true"


def _identity_files(*options):
    printed = subprocess.run(
        [_ssh_harness.SSH, "-G", "-F", "/dev/null", *options, "a.onion"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [line for line in printed.splitlines() if line.startswith("identityfile ")]


def test_a_saved_key_that_is_gone_leaves_ssh_its_usual_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    argv = remote_unlock.build_unlock_argv("a.onion", str(tmp_path / "gone"), "", "boot.pi")
    assert _identity_files(*_options_of(argv)) == _identity_files()


@pytest.mark.parametrize("address", ["abc.onion", "192.168.1.5"])
def test_boot_update_ssh_trusts_only_the_pinned_known_hosts_file(tmp_path, address):
    known_hosts = hostkeys.known_hosts_path(tmp_path)
    argv = remote_target.ssh_argv(Connection("pi", address, "op", known_hosts, []), [], tty=False)
    config = _effective_config("-F", "/dev/null", *_options_of(argv), address)
    assert config["globalknownhostsfile"] == "/dev/null"
    assert config["userknownhostsfile"] == str(known_hosts)
    assert config["stricthostkeychecking"] == "true"


def test_config_block_lets_only_the_lim_known_hosts_decide(tmp_path):
    config = tmp_path / "config"
    config.write_text(hostkeys.config_block("boot.pi", "x.onion", "", tmp_path / "kh"))
    effective = _effective_config("-F", str(config), "boot.pi")
    assert effective["globalknownhostsfile"] == "/dev/null"
    assert effective["userknownhostsfile"] == str(tmp_path / "kh")
