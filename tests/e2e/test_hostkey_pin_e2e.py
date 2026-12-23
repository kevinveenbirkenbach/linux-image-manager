import os
import pwd
import subprocess

import pytest

from lim.core import runner
from lim.core.device import Device
from lim.image import wizard
from lim.image.initramfs.update import remote_target
from lim.image.initramfs.update.remote_target import Connection
from lim.image.plan import ImagePlan
from lim.image.security import hostkeys, unlock
from lim.image.session import ImageSession
from tests.e2e import ssh_harness
from tests.e2e.ssh_harness import UNLOCK_PHRASE, FakeInitramfs

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(
        None in (ssh_harness.SSH, ssh_harness.SSHD, ssh_harness.SSH_KEYGEN),
        reason="needs ssh, sshd and ssh-keygen",
    ),
]

TARGET = "127.0.0.1"


@pytest.fixture
def operator(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    key = tmp_path / "client_key"
    public_key = ssh_harness.keygen(key, "ed25519")
    owner = pwd.struct_passwd(("op", "x", os.getuid(), os.getgid(), "", str(home), "/bin/sh"))
    monkeypatch.setattr(wizard.pwd, "getpwnam", lambda _name: owner)
    env = {"HOME": str(home), "PATH": os.environ["PATH"]}
    return {"home": home, "key": key, "pub": public_key, "env": env}


def _create_image_record(operator, host_public_key):
    answers = wizard._Answers(
        "op", None, operator["key"].with_suffix(".pub"), "pi", "pi", "", replace_record=False
    )
    session = ImageSession(Device("sda"))
    session.root_mount_path = operator["home"].parent / "image"
    session.root_partition_uuid = "uuid-pi"
    (session.root_mount_path / "etc/ssh").mkdir(parents=True, exist_ok=True)
    (session.root_mount_path / "etc/ssh/ssh_host_ecdsa_key.pub").write_text(host_public_key)
    plan = ImagePlan(distribution="arch")
    wizard._save_unlock_record(plan, answers, session, "pi", TARGET)


def _remote_unlock(monkeypatch, operator, server, env):
    results = []

    def run_against_stand_in(argv, **_kwargs):
        argv = ssh_harness.hermetic(argv, server.port, operator["key"], "/dev/null")
        results.append(ssh_harness.deliver(argv, env))
        return results[-1]

    monkeypatch.setattr(runner, "run", run_against_stand_in)
    unlock.remote_unlock()
    return results[-1]


def test_pinned_key_unlocks(tmp_path, operator, answers, monkeypatch):
    with FakeInitramfs(tmp_path / "real", operator["pub"]) as server:
        _create_image_record(operator, server.host_public_key)
        answers("1", "")
        result = _remote_unlock(monkeypatch, operator, server, operator["env"])
        assert result.returncode == 0, result.stderr
        assert "UNLOCKED" in result.stdout
        assert server.passphrase_received() == UNLOCK_PHRASE


def test_impostor_is_refused_before_the_passphrase_prompt(tmp_path, operator, answers, monkeypatch):
    with FakeInitramfs(tmp_path / "real", operator["pub"]) as real:
        _create_image_record(operator, real.host_public_key)
    with FakeInitramfs(tmp_path / "impostor", operator["pub"]) as impostor:
        answers("1", "")
        result = _remote_unlock(monkeypatch, operator, impostor, operator["env"])
        assert result.returncode != 0
        assert "REMOTE HOST IDENTIFICATION HAS CHANGED" in result.stderr
        assert impostor.passphrase_received() is None


def test_generated_ssh_config_block_pins_the_key(tmp_path, operator):
    config = str(operator["home"] / hostkeys.SSH_CONFIG_SUBPATH)
    with FakeInitramfs(tmp_path / "real", operator["pub"]) as server:
        _create_image_record(operator, server.host_public_key)
        argv = ssh_harness.hermetic(["ssh", "boot.pi"], server.port, operator["key"], config)
        result = ssh_harness.deliver(argv, operator["env"])
        assert result.returncode == 0, result.stderr
        assert server.passphrase_received() == UNLOCK_PHRASE
    with FakeInitramfs(tmp_path / "impostor", operator["pub"]) as impostor:
        argv = ssh_harness.hermetic(["ssh", "boot.pi"], impostor.port, operator["key"], config)
        result = ssh_harness.deliver(argv, operator["env"])
        assert result.returncode != 0
        assert impostor.passphrase_received() is None


def _effective_config(*arguments):
    printed = subprocess.run(
        [ssh_harness.SSH, "-G", *arguments], capture_output=True, text=True, check=True
    ).stdout
    return dict(line.split(" ", 1) for line in printed.splitlines())


def _options_of(argv):
    return argv[argv.index("ssh") + 1 : argv.index("--")]


def test_unlock_checks_the_host_key_against_the_pinned_alias_only(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    argv = unlock.build_unlock_argv("a.onion", "", "", "boot.pi")
    config = _effective_config("-F", "/dev/null", *_options_of(argv), "a.onion")
    assert config["hostkeyalias"] == "boot.pi"
    assert config["userknownhostsfile"] == str(tmp_path / hostkeys.KNOWN_HOSTS_SUBPATH)
    assert config["globalknownhostsfile"] == "/dev/null"
    assert config["stricthostkeychecking"] == "true"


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
