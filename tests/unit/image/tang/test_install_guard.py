import re

import pytest

from lim.core.errors import LimError
from lim.image.initramfs.base import InitramfsBackend
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.security import package_hooks

FSTAB = "/dev/mapper/root / ext4 defaults 0 1\n/dev/mmcblk0p1 /boot vfat defaults 0 2\n"


def _planted(tmp_path, relative):
    root = tmp_path / "root"
    host = tmp_path / "host"
    host.mkdir()
    link = root / relative
    link.parent.mkdir(parents=True)
    link.symlink_to(host)
    return root, host, link


def test_a_symlinked_parent_inside_the_root_installs_nothing(tmp_path, fake_runner):
    root, host, link = _planted(tmp_path, "etc/lim")
    source = tmp_path / "unlock-target"
    files = (
        (source, root / "etc/initcpio/hooks/tang", "0644"),
        (source, root / "etc/lim/tang/unlock-target", "0644"),
    )
    with pytest.raises(LimError, match=re.escape(str(link))):
        InitramfsBackend.install_files(root, files)
    assert fake_runner.find("install") == []
    assert list(host.iterdir()) == []


def test_plain_targets_are_installed_with_their_modes(tmp_path, fake_runner):
    root = tmp_path / "root"
    (root / "etc").mkdir(parents=True)
    source = tmp_path / "file"
    files = (
        (source, root / "etc/initcpio/hooks/tang", "0644"),
        (source, root / "etc/lim/tang/wg0.conf", "0600"),
    )
    InitramfsBackend.install_files(root, files)
    assert fake_runner.commands() == [
        ["install", "-D", "-m", mode, str(source), str(target)] for _, target, mode in files
    ]


def test_package_hooks_refuse_a_planted_module_dir(tmp_path, fake_runner):
    root, _, link = _planted(tmp_path, "usr/lib")
    (root / "etc").mkdir()
    (root / "etc/fstab").write_text(FSTAB)
    with pytest.raises(LimError, match=re.escape(str(link))):
        package_hooks.install(MkinitcpioBackend(), root)
    assert fake_runner.find("install") == []
