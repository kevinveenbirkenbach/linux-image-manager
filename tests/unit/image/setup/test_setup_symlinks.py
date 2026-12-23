import pytest

from lim.core.device import Device
from lim.core.errors import LimError
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.plan import ImagePlan
from lim.image.session import ImageSession

HOST_TEXT = "MODULES=()\nBINARIES=()\nUUID=host / ext4 defaults 0 1\n"
PLANS = {
    InitramfsToolsBackend: ImagePlan(distribution="raspios", root_filesystem="ext4"),
    MkinitcpioBackend: ImagePlan(distribution="arch", raspberry_pi_version="4"),
}


def _session():
    session = ImageSession(Device("mmcblk0"))
    session.root_partition_uuid = "ROOT-UUID"
    session.root_mapper_name = "cryptroot"
    return session


def _install_key(backend, root, tmp_path):
    key = tmp_path / "id.pub"
    key.write_text("ssh-ed25519 AAAAnew new@host\n")
    backend.install_authorized_key(root, key)


def _register(backend, root, _tmp_path):
    backend.register_encrypted_root(PLANS[type(backend)], _session(), root)


def _configure(backend, root, _tmp_path):
    backend.configure_initramfs(PLANS[type(backend)], root)


def _boot(backend, root, _tmp_path):
    (root / "etc").mkdir()
    (root / "etc/hostname").write_text("pi\n")
    session = _session()
    session.boot_mount_path = root / "boot"
    backend.configure_bootloader(PLANS[type(backend)], session, root)


CASES = [
    (InitramfsToolsBackend, _install_key, "etc/dropbear/initramfs/authorized_keys"),
    (InitramfsToolsBackend, _install_key, "etc/dropbear"),
    (InitramfsToolsBackend, _register, "etc/fstab"),
    (InitramfsToolsBackend, _register, "etc/crypttab"),
    (InitramfsToolsBackend, _configure, "etc/initramfs-tools/initramfs.conf"),
    (InitramfsToolsBackend, _boot, "boot/config.txt"),
    (InitramfsToolsBackend, _boot, "boot/cmdline.txt"),
    (MkinitcpioBackend, _install_key, "etc/dropbear/root_key"),
    (MkinitcpioBackend, _install_key, "etc/dropbear"),
    (MkinitcpioBackend, _register, "etc/fstab"),
    (MkinitcpioBackend, _register, "etc/crypttab"),
    (MkinitcpioBackend, _configure, "etc/mkinitcpio.conf"),
    (MkinitcpioBackend, _boot, "boot/boot.txt"),
    (MkinitcpioBackend, _boot, "boot/cmdline.txt"),
]


@pytest.mark.parametrize(("backend", "step", "relative"), CASES)
def test_a_symlink_in_the_image_keeps_the_encryption_setup_off_the_host(
    backend, step, relative, tmp_path, fake_runner
):
    root = tmp_path / "root"
    outside = tmp_path / "host-file"
    outside.write_text(HOST_TEXT)
    link = root / relative
    link.parent.mkdir(parents=True)
    link.symlink_to(outside)
    with pytest.raises(LimError, match="Refusing to follow the symlink"):
        step(backend(), root, tmp_path)
    assert outside.read_text() == HOST_TEXT
    assert fake_runner.commands() == []
