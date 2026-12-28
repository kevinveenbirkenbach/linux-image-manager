import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from lim import packages
from lim.core.errors import LimError
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.plan import ImagePlan
from lim.image.security import encryption
from lim.image.security.tang.options import NO_TANG
from tests.unit.image.initramfs._boot_update_image import build_image
from tests.unit.image.initramfs.remote._fakes import ROOT_ENTRY

BUILDER = Path(__file__).parents[4] / "fixtures/update-initramfs.sh"
UNLOCK_LISTING = f"usr/sbin/dropbear\nroot-Ab12/.ssh/authorized_keys\n{ROOT_ENTRY}\n"


class Image:
    def __init__(self, tmp_path, runner, monkeypatch):
        self.session = build_image(tmp_path, InitramfsToolsBackend())
        self.root = self.session.root_mount_path
        self.builder = self.root / "usr/sbin/update-initramfs"
        self.builder.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(BUILDER, self.builder)
        self.builds = []
        self.kernels = ["6.6-v8"]
        runner.outputs["lsinitramfs"] = UNLOCK_LISTING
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
            for kernel in self.kernels:
                (self.root / f"boot/initrd.img-{kernel}").write_bytes(b"initramfs")
        return self._run(command, **options)


@pytest.fixture
def image(tmp_path, fake_runner, monkeypatch):
    return Image(tmp_path, fake_runner, monkeypatch)


def _encrypt(image, tang, **plan_options):
    plan = ImagePlan(distribution="raspios", root_filesystem="ext4", **plan_options)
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


def test_the_built_initramfs_is_listed_inside_the_image(image, fake_runner):
    _encrypt(image, NO_TANG)
    listed = fake_runner.find("chroot", "lsinitramfs")
    assert [(command[1], command[-1]) for command in listed] == [
        (str(image.root), "/boot/initrd.img-6.6-v8")
    ]


def test_a_build_without_a_kernel_is_no_finished_image(image):
    image.kernels = []
    with pytest.raises(LimError, match="No rebuilt initramfs"):
        _encrypt(image, NO_TANG)


def test_a_kernel_that_was_set_aside_needs_no_initramfs(image):
    (image.root / "boot/vmlinuz-6.1-v8.bak").touch()
    _encrypt(image, NO_TANG)


def test_a_kernel_without_an_initramfs_is_no_finished_image(image):
    for kernel in ("6.6-v8", "6.6-2712"):
        (image.root / f"boot/vmlinuz-{kernel}").touch()
    with pytest.raises(LimError, match=r"no initramfs for 6\.6-2712;"):
        _encrypt(image, NO_TANG)


@pytest.mark.parametrize(
    ("tor", "listing", "missing"),
    [
        (False, f"usr/sbin/dropbear\n{ROOT_ENTRY}\n", "lacks authorized_keys;"),
        (True, UNLOCK_LISTING, "lacks tor, onion key;"),
    ],
)
def test_an_initramfs_without_its_unlock_parts_is_no_finished_image(
    image, fake_runner, tor, listing, missing
):
    fake_runner.outputs["lsinitramfs"] = listing
    with pytest.raises(LimError, match=missing):
        _encrypt(image, NO_TANG, tor_unlock=tor)
