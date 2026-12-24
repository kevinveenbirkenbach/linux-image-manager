import os
import shutil
from pathlib import Path

import pytest

from lim.image import crossarch
from tests.e2e.image.source import artifacts

VERIFY_TOOLS = ("gpg", "gpgconf", "dirmngr", "wget", "mkfs.ext4", "mkfs.vfat", "mcopy", "sfdisk")
ROOT_TOOLS = (
    *VERIFY_TOOLS,
    "blkid",
    "bsdtar",
    "chroot",
    "cryptsetup",
    "fdisk",
    "losetup",
    "lsblk",
    "rsync",
    "udevadm",
    "unxz",
    "wipefs",
)
QEMU_ARM_STATIC = Path("/usr/bin/qemu-arm-static")


def _missing(tools: tuple[str, ...]) -> list[str]:
    return [tool for tool in tools if shutil.which(tool) is None]


def verify_tools() -> pytest.MarkDecorator:
    absent = _missing(VERIFY_TOOLS)
    return pytest.mark.skipif(bool(absent), reason=f"needs {', '.join(absent)}")


def root_tools() -> pytest.MarkDecorator:
    absent = _missing(ROOT_TOOLS)
    return pytest.mark.skipif(
        os.geteuid() != 0 or bool(absent),
        reason=f"needs root (euid {os.geteuid()}) and these missing tools: {absent}",
    )


def raspberry_chroot() -> pytest.MarkDecorator:
    return pytest.mark.skipif(
        artifacts.static_busybox() is None or not QEMU_ARM_STATIC.is_file(),
        reason="needs a statically linked busybox (busybox-static) and "
        f"{QEMU_ARM_STATIC} (qemu-user-static)",
    )


def cross_arch_ready() -> pytest.MarkDecorator:
    ready = crossarch.runs_natively("aarch64") or crossarch.qemu_binfmt_enabled("aarch64")
    return pytest.mark.skipif(
        not ready,
        reason="the guided Pi 4 flow needs an aarch64 host or the qemu-aarch64 binfmt handler",
    )
