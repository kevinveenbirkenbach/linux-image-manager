import pytest

from lim.core.errors import LimError
from lim.image.security import hostkeys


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
