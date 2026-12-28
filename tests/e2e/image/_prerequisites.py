import os
import shutil

import pytest

from lim.image import crossarch
from tests.e2e.image.source import _artifacts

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


def ssh_client() -> pytest.MarkDecorator:
    return pytest.mark.skipif(bool(_missing(("ssh",))), reason="needs ssh (openssh-client)")


def _runs_a_pi_4_image() -> bool:
    return crossarch.runs_natively("aarch64") or crossarch.qemu_binfmt_enabled("aarch64")


def cross_arch_ready() -> pytest.MarkDecorator:
    return pytest.mark.skipif(
        not _runs_a_pi_4_image(),
        reason="the Pi 4 flow needs an aarch64 host or the qemu-aarch64 binfmt handler",
    )


def raspberry_chroot() -> pytest.MarkDecorator:
    return pytest.mark.skipif(
        _artifacts.static_busybox() is None or not _runs_a_pi_4_image(),
        reason="needs a statically linked busybox (busybox-static) and an aarch64 host or the "
        "qemu-aarch64 binfmt handler (qemu-user-static)",
    )
