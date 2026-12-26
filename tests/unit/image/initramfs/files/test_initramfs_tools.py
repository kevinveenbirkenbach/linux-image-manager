import pytest

from lim.core.device import Device
from lim.image.initramfs import initramfs_tools
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.plan import ImagePlan
from lim.image.session import ImageSession


@pytest.mark.parametrize(
    ("shipped", "enabled"),
    [
        ("arm_64bit=1", "arm_64bit=1\n[all]\nauto_initramfs=1\n"),
        ("a=1\n[cm5]\nb=2\n", "a=1\n[cm5]\nb=2\n[all]\nauto_initramfs=1\n"),
        (
            "[pi4]\nauto_initramfs=1\n",
            "[pi4]\nauto_initramfs=1\n[all]\nauto_initramfs=1\n",
        ),
        ("auto_initramfs=1\n[cm5]\nb=2\n", "auto_initramfs=1\n[cm5]\nb=2\n"),
        ("[cm5]\nb=2\n[all]\nauto_initramfs=1\n", "[cm5]\nb=2\n[all]\nauto_initramfs=1\n"),
    ],
)
def test_the_initramfs_is_used_on_every_model(tmp_path, shipped, enabled):
    root = tmp_path / "root"
    (root / "etc").mkdir(parents=True)
    (root / "etc/hostname").write_text("pi\n")
    session = ImageSession(Device("sda"))
    session.boot_mount_path = tmp_path
    (session.boot_mount_path / "cmdline.txt").write_text("root=PARTUUID=abcd-02\n")
    config = session.boot_mount_path / "config.txt"
    config.write_text(shipped)
    InitramfsToolsBackend().configure_bootloader(ImagePlan(distribution="raspios"), session, root)
    assert config.read_text() == enabled


def test_no_public_half_of_an_old_host_key_is_left(tmp_path, monkeypatch):
    folder = tmp_path / "etc/dropbear/initramfs"
    folder.mkdir(parents=True)
    for kind in ("ed25519", "ecdsa", "rsa"):
        (folder / f"dropbear_{kind}_host_key").write_text("old")
        (folder / f"dropbear_{kind}_host_key.pub").write_text("old")

    def dropbearkey(root, argv):
        key = root / argv[-1].lstrip("/")
        for made in (key, key.with_name(f"{key.name}.pub")):
            assert not made.exists()
            made.write_text("new")

    monkeypatch.setattr(initramfs_tools, "chroot_run", dropbearkey)
    InitramfsToolsBackend().rotate_host_keys(tmp_path)
    assert [path.read_text() for path in folder.iterdir()] == ["new"] * 6
