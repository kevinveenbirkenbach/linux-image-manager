import subprocess

import pytest

from lim.core.errors import LimError
from lim.image.security import hostkeys


@pytest.fixture
def ssh_dir(tmp_path, monkeypatch):
    folder = tmp_path / "etc/ssh"
    folder.mkdir(parents=True)
    monkeypatch.setattr(hostkeys, "chroot_run", lambda *_args: None)
    monkeypatch.setattr(
        hostkeys.runner, "run", lambda cmd, **_options: subprocess.run(cmd, check=True)
    )
    return folder


def _contents(folder):
    return {path.name: path.read_bytes() for path in folder.iterdir()}


def test_the_host_creates_the_rsa_key_and_leaves_the_other_kinds_to_the_image(tmp_path, ssh_dir):
    hostkeys.generate_system_keys(tmp_path)
    assert set(_contents(ssh_dir)) == {"ssh_host_rsa_key", "ssh_host_rsa_key.pub"}
    assert (ssh_dir / "ssh_host_rsa_key").stat().st_mode & 0o777 == 0o600


def test_an_existing_key_is_kept(tmp_path, ssh_dir):
    hostkeys.generate_system_keys(tmp_path)
    created = _contents(ssh_dir)
    hostkeys.generate_system_keys(tmp_path)
    assert _contents(ssh_dir) == created


def test_a_host_without_ssh_keygen_leaves_every_key_to_the_image(
    tmp_path, fake_runner, monkeypatch
):
    monkeypatch.setenv("PATH", str(tmp_path))
    hostkeys.generate_system_keys(tmp_path)
    assert [cmd[0] for cmd in fake_runner.commands()] == ["chroot"]


@pytest.mark.parametrize(
    "link", ["etc/ssh", "etc/ssh/ssh_host_rsa_key", "etc/ssh/ssh_host_rsa_key.pub"]
)
def test_the_key_never_leaves_the_image_through_a_symlink(tmp_path, fake_runner, link):
    (tmp_path / link).parent.mkdir(parents=True)
    (tmp_path / link).symlink_to(tmp_path / "outside")
    with pytest.raises(LimError, match="symlink"):
        hostkeys.generate_system_keys(tmp_path)
    assert fake_runner.commands() == []
