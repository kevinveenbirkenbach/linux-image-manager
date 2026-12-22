import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from lim import packages
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.plan import ImagePlan
from lim.image.security import encryption
from lim.image.security.tang.options import NO_TANG
from tests.unit.image.initramfs.boot_update_image import build_image


class Image:
    def __init__(self, tmp_path, runner, monkeypatch):
        self.session = build_image(tmp_path, InitramfsToolsBackend())
        self.root = self.session.root_mount_path
        self.builder = self.root / "usr/sbin/update-initramfs"
        self.builder.parent.mkdir(parents=True, exist_ok=True)
        self.builder.write_text("#!/bin/sh\n")
        self.builder.chmod(0o755)
        self.builds = []
        self._run = runner.run
        monkeypatch.setattr(packages.runner, "run", self.run)

    def _triggers_a_build(self, command):
        given = [part for part in command if part.startswith("DPkg::Path=")]
        folders = given[0].removeprefix("DPkg::Path=") if given else "/usr/sbin"
        path = ":".join(f"{self.root}{folder}" for folder in folders.split(":"))
        return Path(shutil.which("update-initramfs", path=path)).resolve() == self.builder

    def run(self, command, **options):
        parts = [str(part) for part in command]
        if "install" in parts and any(part.endswith("-initramfs") for part in parts):
            self.builds += ["packages"] if self._triggers_a_build(parts) else []
        elif "update-initramfs" in parts:
            self.builds.append("lim")
        return self._run(command, **options)


@pytest.fixture
def image(tmp_path, fake_runner, monkeypatch):
    return Image(tmp_path, fake_runner, monkeypatch)


def _encrypt(image, tang):
    plan = ImagePlan(distribution="raspios", root_filesystem="ext4")
    keys = image.root.parent / "authorized_keys"
    keys.write_text("ssh-ed25519 AAAA operator\n")
    (image.session.boot_mount_path / "cmdline.txt").write_text("root=/dev/mapper/x\n")
    encryption.configure_encryption(plan, image.session, keys, tang)


def test_an_encrypted_image_builds_its_initramfs_once(image):
    _encrypt(image, NO_TANG)
    assert image.builds == ["lim"]


def test_a_tang_image_builds_its_initramfs_once(image, tmp_path, monkeypatch):
    config = tmp_path / "transport.json"
    config.touch()

    def bind(*_args):
        packages.install_packages("raspios", image.root, "clevis-initramfs")

    monkeypatch.setattr(encryption.tang_flow, "bind", bind)
    _encrypt(image, replace(NO_TANG, transport_config=config))
    assert image.builds == ["lim"]
