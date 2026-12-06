import contextlib

import pytest

from tests.e2e.image import answers, blockdev, prerequisites
from tests.e2e.image.source import artifacts

pytestmark = [
    pytest.mark.e2e_root,
    prerequisites.root_tools(),
    pytest.mark.usefixtures("image_cache"),
]

FLOW_TIMEOUT = 900
PUBLIC_KEY = "ssh-ed25519 AAAA-stand-in-public-key lim-e2e\n"


def _flash(world, steps):
    outcome = world.converse(["--type", "image"], steps, FLOW_TIMEOUT)
    assert outcome.returncode == 0, outcome.output
    return outcome


@contextlib.contextmanager
def _copied_root(target, mountpoint):
    root_partition = f"{target}p2"
    assert blockdev.is_luks(root_partition)
    mapper_name = f"lim-e2e-check-{target.removeprefix('/dev/')}"
    with (
        blockdev.unlocked(root_partition, answers.LUKS_PHRASE, mapper_name) as mapper,
        blockdev.mounted(mapper, mountpoint) as root,
    ):
        release = "etc/lim-e2e-release"
        assert (root / release).read_bytes() == (artifacts.ROOTFS / release).read_bytes()
        assert not (root / artifacts.STOCK_HOST_KEY).exists()
        yield root


@prerequisites.raspberry_chroot()
def test_signed_arch_tarball_lands_on_a_luks_root_with_the_pi_configured(world, target, tmp_path):
    tarball = artifacts.rootfs_tarball(tmp_path / "rootfs.tar.gz", artifacts.static_busybox())
    world.publish_arch(tarball.read_bytes(), tarball.read_bytes(), world.signer)
    public_key = tmp_path / "id_ed25519.pub"
    public_key.write_text(PUBLIC_KEY)

    _flash(world, answers.arch_image(target, str(public_key)))

    assert world.downloaded() == [world.arch_image, f"{world.arch_image}.sig"]
    assert world.mirror.key_lookups()
    luks_uuid = blockdev.uuid(f"{target}p2")
    boot_uuid = blockdev.uuid(f"{target}p1")
    with blockdev.mounted(f"{target}p1", tmp_path / "boot") as boot:
        assert f"cryptdevice=UUID={luks_uuid}:" in (boot / "cmdline.txt").read_text()
        assert (boot / "config.txt").read_bytes() == (
            artifacts.ROOTFS / "boot/config.txt"
        ).read_bytes()
    with _copied_root(target, tmp_path / "root") as root:
        assert not list((root / "boot").iterdir())
        assert (root / "etc/hostname").read_text().strip() == answers.HOSTNAME
        assert (root / "etc/sudoers.d/alarm").is_file()
        assert (root / "home/alarm/.ssh/authorized_keys").read_text() == PUBLIC_KEY
        assert (root / "etc/dropbear/root_key").read_text() == PUBLIC_KEY
        assert f"UUID={luks_uuid} none luks" in (root / "etc/crypttab").read_text()
        fstab = (root / "etc/fstab").read_text()
        assert f"UUID={luks_uuid}" in fstab
        assert f"UUID={boot_uuid}" in fstab
        assert "encryptssh" in (root / "etc/mkinitcpio.conf").read_text()
        assert "mkinitcpio -vP" in (root / artifacts.TOOL_LOG).read_text()


def test_checksummed_disk_image_is_copied_into_a_luks_root(world, target, tmp_path):
    image = artifacts.disk_image_xz(tmp_path / "disk.img.xz", tmp_path).read_bytes()
    world.publish_disk(image, image)

    _flash(world, answers.disk_image(target))

    assert world.downloaded() == [world.disk_image]
    boot_uuid = blockdev.uuid(f"{target}p1")
    with blockdev.mounted(f"{target}p1", tmp_path / "boot") as boot:
        assert (boot / "cmdline.txt").read_bytes() == (
            artifacts.ROOTFS / "boot/cmdline.txt"
        ).read_bytes()
    with _copied_root(target, tmp_path / "root") as root:
        assert (root / "etc/fstab").read_text().split()[0] == f"UUID={boot_uuid}"
