import re
from pathlib import Path

import pytest

from lim.core.errors import LimError
from lim.image.initramfs.base import InitramfsBackend
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.initramfs.update import backup
from lim.image.initramfs.update import run as boot_update
from lim.image.security import package_hooks
from lim.image.security.tamper import records
from lim.image.security.tang import hashes
from lim.image.security.tang.options import NO_TANG
from tests.unit.image.initramfs.boot_update_image import make_options, recorded_image
from tests.unit.image.tang.tamper.conftest import leave_failed_transaction, watch_image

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


def test_the_baseline_refuses_a_store_folder_behind_a_symlink(tmp_path):
    root, host, link = _planted(tmp_path, "etc/lim")
    boot = tmp_path / "boot"
    boot.mkdir()
    (boot / "cmdline.txt").write_text("root=/dev/mapper/root\n")
    with pytest.raises(LimError, match=re.escape(str(link))):
        package_hooks.baseline(root, boot)
    assert list(host.iterdir()) == []


class WatchedImage:
    def __init__(self, tmp_path, home, monkeypatch):
        self.backend, self.session = recorded_image(tmp_path, home, "/k")
        self.root, self.boot = self.session.root_mount_path, self.session.boot_mount_path
        self.store = watch_image(self.root, Path("/boot/firmware"))
        hashes.write(self.store, hashes.hash_boot_dir(self.boot))
        self.backups = home / backup.BACKUPS_SUBPATH
        monkeypatch.setattr(self.backend, "rebuild_initramfs", self._rebuild)

    def _rebuild(self, _root):
        (self.boot / "initramfs8").write_bytes(b"initramfs rebuilt by lim")

    def link_out(self, folder, outside):
        folder.rename(outside)
        folder.symlink_to(outside)
        return outside

    def update(self):
        boot_update.update_image(make_options(), self.session, self.backend, NO_TANG)


@pytest.fixture
def watched(tmp_path, home, monkeypatch, fake_runner):
    return WatchedImage(tmp_path, home, monkeypatch)


def test_a_hash_store_behind_a_symlink_is_refused_before_any_write(watched, tmp_path):
    outside = watched.link_out(watched.store.parent, tmp_path / "outside") / watched.store.name
    before = outside.read_bytes()
    with pytest.raises(LimError, match="symlink"):
        watched.update()
    assert outside.read_bytes() == before
    assert not watched.backups.exists()
    assert (watched.boot / "initramfs8").read_bytes() == b"old initramfs"


def test_a_pending_folder_behind_a_symlink_is_refused_before_any_write(
    watched, tmp_path, monkeypatch
):
    leave_failed_transaction(watched.root, {"start4.elf": b"firmware v2"}, monkeypatch)
    (watched.boot / "start4.elf").write_bytes(b"firmware v2")
    outside = watched.link_out(records.pending_dir(watched.root), tmp_path / "pending")
    left = sorted(path.name for path in outside.iterdir())
    with pytest.raises(LimError, match="symlink"):
        watched.update()
    assert sorted(path.name for path in outside.iterdir()) == left
    assert not watched.backups.exists()
