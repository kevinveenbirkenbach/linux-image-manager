import os
import shutil

from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from tests.unit.image.initramfs._boot_update_image import (
    OLD_KEY,
    build_image,
    mkinitcpio_image,
    writes_images,
)


def raspios(tmp_path, monkeypatch):
    backend = InitramfsToolsBackend()
    session = build_image(tmp_path, backend)
    firmware = session.root_mount_path / "boot/firmware"
    shutil.move(session.boot_mount_path, firmware)
    session.boot_mount_path = firmware
    (firmware / "config.txt").write_text("auto_initramfs=1\n")
    initrd = session.root_mount_path / "boot/initrd.img-6.6-v8"
    initrd.write_bytes(b"old initrd")
    os.utime(initrd, ns=(1, 1))

    def rebuild(root):
        for image in backend.initramfs_images(root, firmware):
            later = image.stat().st_mtime_ns + 1
            image.write_bytes(b"new initramfs")
            os.utime(image, ns=(later, later))

    monkeypatch.setattr(backend, "rebuild_initramfs", rebuild)
    return backend, session, firmware, initrd


def arch(tmp_path, monkeypatch):
    backend, session = mkinitcpio_image(tmp_path)
    keys = backend.authorized_keys_path(session.root_mount_path)
    keys.write_text(f"{OLD_KEY}\n")
    image = session.boot_mount_path / "initramfs-linux.img"
    rebuild = writes_images(backend, session, lambda _root: image.write_bytes(b"new initramfs"))
    monkeypatch.setattr(backend, "rebuild_initramfs", rebuild)
    return backend, session, image


def without_tor(backend, session):
    root = session.root_mount_path
    for _, target, _ in backend.tor_files(root):
        target.unlink()
    settings = root / "etc/mkinitcpio.conf"
    if settings.is_file():
        settings.write_text(settings.read_text().replace(" tor ", " "))
