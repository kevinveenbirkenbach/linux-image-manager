import pytest

from lim.image import crossarch
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from tests.unit.image.initramfs._boot_update_image import build_image, plugged_device
from tests.unit.image.initramfs.files._open_image import leave_open


@pytest.fixture
def old_image(tmp_path):
    backend = InitramfsToolsBackend()
    session = build_image(tmp_path, backend)
    root = session.root_mount_path
    (root / "boot/firmware").mkdir()
    return backend, session, leave_open(root)


@pytest.fixture
def plugged(old_image, monkeypatch, fake_runner):
    backend, image, initrd = old_image

    def mount_folders(session):
        session.root_mount_path = image.root_mount_path
        session.boot_mount_path = image.boot_mount_path

    def rebuild(_backend, root):
        backend.rebuild_initramfs(root)

    plugged_device(monkeypatch, mount_folders)
    monkeypatch.setattr(InitramfsToolsBackend, "rebuild_initramfs", rebuild)
    monkeypatch.setattr(crossarch, "image_architecture", lambda _root: "aarch64")
    monkeypatch.setattr(crossarch, "ensure_ready", lambda _architecture: None)
    fake_runner.outputs = {
        "dumpe2fs": "Filesystem features:      has_journal extent",
        "/dev/mapper": "ext4",
        "/dev/sda1 -s TYPE": "vfat",
        "TYPE": "crypto_LUKS",
    }
    return image.root_mount_path, initrd
