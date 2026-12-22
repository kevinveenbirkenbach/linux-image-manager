import subprocess

import pytest

from lim.core.errors import LimError
from lim.image.security import hostkeys


def test_the_image_only_fills_in_keys_the_host_did_not_create(tmp_path, monkeypatch):
    (tmp_path / "etc/ssh").mkdir(parents=True)
    monkeypatch.setattr(hostkeys, "chroot_run", lambda *_args: None)
    monkeypatch.setattr(
        hostkeys.runner, "run", lambda cmd, **_options: subprocess.run(cmd, check=True)
    )
    hostkeys.generate_system_keys(tmp_path)
    created = {path.name: path.read_bytes() for path in (tmp_path / "etc/ssh").iterdir()}
    assert {"ssh_host_rsa_key", "ssh_host_ecdsa_key", "ssh_host_ed25519_key"} <= set(created)
    hostkeys.generate_system_keys(tmp_path)
    assert {p.name: p.read_bytes() for p in (tmp_path / "etc/ssh").iterdir()} == created


def test_a_host_without_ssh_keygen_leaves_the_keys_to_the_image(tmp_path, fake_runner, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    hostkeys.generate_system_keys(tmp_path)
    assert [cmd[0] for cmd in fake_runner.commands()] == ["chroot"]


def test_host_keys_never_leave_the_image_through_a_symlink(tmp_path, fake_runner):
    (tmp_path / "etc").mkdir()
    (tmp_path / "etc/ssh").symlink_to("/etc/ssh")
    with pytest.raises(LimError, match="symlink"):
        hostkeys.generate_system_keys(tmp_path)
    assert fake_runner.commands() == []
