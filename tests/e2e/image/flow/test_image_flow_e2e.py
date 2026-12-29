import hashlib
import lzma
import re
from pathlib import Path

import pytest

from lim.image.initramfs import keygen, mkinitcpio_hooks
from lim.image.initramfs.update import backup
from tests._keys import PUBLIC_KEY
from tests.e2e.image import _answers, _blockdev, _prerequisites
from tests.e2e.image.flow._steps import (
    FLOW_TIMEOUT,
    NEW_KEY,
    boot_update,
    copied_root,
    flash,
    flash_arch,
)
from tests.e2e.image.guided.weekly import _build
from tests.e2e.image.source import _artifacts

pytestmark = [
    pytest.mark.e2e_root,
    _prerequisites.root_tools(),
    pytest.mark.usefixtures("image_cache"),
]

ONION = re.compile(r"Onion unlock address: (\S+)")


def _digest(tree):
    return {
        str(path.relative_to(tree)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(tree.rglob("*"))
        if path.is_file() and not path.is_symlink()
    }


def _snapshot(target, tmp_path, label):
    with _blockdev.mounted(f"{target}p1", tmp_path / f"{label}-boot") as boot:
        boot_files = _digest(boot)
    with copied_root(target, tmp_path / f"{label}-root") as root:
        return boot_files, _digest(root)


@_prerequisites.raspberry_chroot()
def test_signed_arch_tarball_lands_on_a_luks_root_with_the_pi_configured(world, target, tmp_path):
    flash_arch(world, target, tmp_path, _artifacts.stand_ins(), "n")

    assert world.downloaded() == [world.arch_image, f"{world.arch_image}.sig"]
    assert world.mirror.key_lookups()
    luks_uuid = _blockdev.uuid(f"{target}p2")
    boot_uuid = _blockdev.uuid(f"{target}p1")
    with _blockdev.mounted(f"{target}p1", tmp_path / "boot") as boot:
        assert f"cryptdevice=UUID={luks_uuid}:" in (boot / "cmdline.txt").read_text()
        assert (boot / "config.txt").read_bytes() == (
            _artifacts.ROOTFS / "boot/config.txt"
        ).read_bytes()
    with copied_root(target, tmp_path / "root") as root:
        assert not list((root / "boot").iterdir())
        assert (root / "etc/hostname").read_text().strip() == _answers.HOSTNAME
        assert (root / "etc/sudoers.d/alarm").is_file()
        assert (root / "home/alarm/.ssh/authorized_keys").read_text() == PUBLIC_KEY
        assert (root / "etc/dropbear/root_key").read_text() == PUBLIC_KEY
        assert f"UUID={luks_uuid} none luks" in (root / "etc/crypttab").read_text()
        fstab = (root / "etc/fstab").read_text()
        assert f"/dev/mapper/linux-image-manager-{luks_uuid}  / " in fstab
        assert f"UUID={boot_uuid}" in fstab
        assert "encryptssh" in (root / "etc/mkinitcpio.conf").read_text()
        assert "mkinitcpio -vP" in (root / _artifacts.TOOL_LOG).read_text()


@_prerequisites.raspberry_chroot()
def test_image_prints_the_onion_address_the_arch_disk_is_unlocked_at(world, target, tmp_path):
    outcome = flash_arch(world, target, tmp_path, _artifacts.stand_ins(), "y")
    [address] = ONION.findall(outcome.output)
    with copied_root(target, tmp_path / "root") as root:
        _, (path, array) = mkinitcpio_hooks.effective_hooks(root)
        assert {"tor", "dropbear", "encryptssh"} <= set(mkinitcpio_hooks.hook_names(array, path))
        assert (root / keygen.ONION_STAGING_DIR / "hostname").read_text().strip() == address


def test_checksummed_disk_image_is_written_to_the_device_as_is(world, target, tmp_path):
    image = _artifacts.disk_image_xz(tmp_path / "disk.img.xz", tmp_path).read_bytes()
    world.publish_disk(image, image)

    flash(world, _answers.disk_image(target))

    assert world.downloaded() == [world.disk_image]
    raw = lzma.decompress(image)
    with Path(target).open("rb") as device:
        assert device.read(len(raw)) == raw


@_prerequisites.raspberry_chroot()
def test_boot_update_adds_a_key_once_and_check_turns_current(world, target, tmp_path):
    flash_arch(world, target, tmp_path, _artifacts.stand_ins(), "n")
    new_key = tmp_path / "new.pub"
    new_key.write_text(NEW_KEY)
    home = tmp_path / "home"

    before = _snapshot(target, tmp_path, "before")
    pending = boot_update(world, target, home, ["--check", "--authorized-key", str(new_key)])
    assert pending.returncode == 1, pending.output
    assert "changed  /etc/dropbear/root_key" in pending.output
    assert _snapshot(target, tmp_path, "after-check") == before

    for _ in range(2):
        outcome = boot_update(world, target, home, ["--authorized-key", str(new_key)])
        assert outcome.returncode == 0, outcome.output
    current = boot_update(world, target, home, ["--check", "--authorized-key", str(new_key)])
    assert current.returncode == 0, current.output

    with copied_root(target, tmp_path / "root") as root:
        assert (root / "etc/dropbear/root_key").read_text() == PUBLIC_KEY + NEW_KEY
        assert (root / "etc/dropbear/root_key").stat().st_mode & 0o777 == 0o600
        assert (root / _artifacts.TOOL_LOG).read_text().count("mkinitcpio -vP") == 3
    backups = sorted((home / backup.BACKUPS_SUBPATH / _answers.HOSTNAME).iterdir())
    assert len(backups) == 2
    assert all(entry.stat().st_mode & 0o777 == 0o700 for entry in backups)


@_prerequisites.raspberry_chroot()
def test_boot_update_restores_the_backup_after_a_failed_tor_setup(world, target, tmp_path):
    without_tor = [tool for tool in _artifacts.stand_ins() if tool.stem != "tor"]
    flash_arch(world, target, tmp_path, without_tor, "n")
    new_key = tmp_path / "new.pub"
    new_key.write_text(NEW_KEY)

    outcome = boot_update(
        world, target, tmp_path / "home", ["--authorized-key", str(new_key), "--add-tor-unlock"]
    )

    assert outcome.returncode == 1, outcome.output
    assert "restored the backup" in outcome.output
    with copied_root(target, tmp_path / "after") as root:
        assert (root / "etc/dropbear/root_key").read_text() == PUBLIC_KEY


@_prerequisites.raspberry_chroot()
def test_chroot_closes_the_disk_when_its_shell_ends(world, target, tmp_path):
    flash_arch(world, target, tmp_path, _artifacts.stand_ins(), "n")

    steps = _answers.chroot(target, "cat /etc/hostname; exit 3")
    outcome = world.converse(["--type", "chroot"], steps, FLOW_TIMEOUT)

    assert outcome.returncode == 0, outcome.output
    assert _answers.HOSTNAME in outcome.output.partition(_answers.INSIDE)[2]
    _build.assert_nothing_is_left(target, outcome.output)
