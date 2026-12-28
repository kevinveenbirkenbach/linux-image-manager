import contextlib
import dataclasses
import os
from collections.abc import Iterator
from pathlib import Path

from lim.image.initramfs import keygen
from tests.e2e._dialog import Step
from tests.e2e.fixtures import account
from tests.e2e.qemu._config import QemuSpec, qemu_binary

UPDATE_TIMEOUT = 1200
EXPORT_MAPPER = "lim-e2e-boot-update"
REQUIRED_TOOLS = [
    qemu_binary("x86_64"),
    "debootstrap",
    "cryptsetup",
    "tor",
    "ncat",
    "sfdisk",
    "mkfs.vfat",
    "losetup",
    "udevadm",
    "ssh",
    "ssh-keygen",
]


@contextlib.contextmanager
def _attached(image: Path) -> Iterator[str]:
    loop = account.sudo(["losetup", "--find", "--show", "--partscan", str(image)], None)
    try:
        account.sudo(["udevadm", "settle"], None)
        yield loop
    finally:
        account.sudo(["losetup", "-d", loop], None)


@contextlib.contextmanager
def _root(loop: str, passphrase: str, mountpoint: Path) -> Iterator[Path]:
    account.sudo(
        ["cryptsetup", "open", "--key-file", "-", f"{loop}p2", EXPORT_MAPPER], passphrase.encode()
    )
    try:
        mountpoint.mkdir(parents=True, exist_ok=True)
        account.sudo(["mount", "-o", "ro", f"/dev/mapper/{EXPORT_MAPPER}", str(mountpoint)], None)
        try:
            yield mountpoint
        finally:
            account.sudo(["umount", str(mountpoint)], None)
    finally:
        account.sudo(["cryptsetup", "close", EXPORT_MAPPER], None)


def _export(spec: QemuSpec, root: Path) -> QemuSpec:
    initrd = account.sudo(
        ["find", str(root / "boot"), "-maxdepth", "1", "-name", "initrd.img-*"], None
    )
    exported = spec.work_dir / "initramfs-updated"
    account.sudo(["install", "-m", "0644", max(initrd.splitlines()), str(exported)], None)
    onion = account.sudo(["cat", str(root / keygen.ONION_STAGING_DIR / "hostname")], None)
    return dataclasses.replace(spec, initramfs_path=exported, onion_address=onion)


def _exported(spec: QemuSpec, loop: str) -> QemuSpec:
    with _root(loop, spec.passphrase, spec.work_dir / "updated-root") as root:
        return _export(spec, root)


def export_boot(spec: QemuSpec) -> QemuSpec:
    with _attached(spec.image_path) as loop:
        return _exported(spec, loop)


def update(spec: QemuSpec, flags: list[str], later_steps: list[Step]) -> QemuSpec:
    with account.throwaway() as user, _attached(spec.image_path) as loop:
        name = loop.removeprefix("/dev/")
        steps = [
            Step("its device name", name),
            Step("Type the device name", name),
            Step("luksOpen", spec.passphrase),
            *later_steps,
        ]
        outcome = account.run_lim_as(
            user,
            ["--type", "boot-update", "--auto-confirm", *flags],
            steps=steps,
            env={"PATH": os.environ["PATH"], "LC_ALL": "C", "PYTHONUNBUFFERED": "1"},
            timeout=UPDATE_TIMEOUT,
        )
        if outcome.returncode != 0:
            raise AssertionError(f"lim --type boot-update failed:\n{outcome.output}")
        return _exported(spec, loop)
