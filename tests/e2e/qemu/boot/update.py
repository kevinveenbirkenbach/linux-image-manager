import contextlib
import dataclasses
import os
import subprocess
from collections.abc import Iterator
from pathlib import Path

from lim.image.initramfs import keygen
from tests.e2e.dialog import MAIN_PATH, Step, run_lim
from tests.e2e.qemu.config import QemuSpec

UPDATE_TIMEOUT = 1200
EXPORT_MAPPER = "lim-e2e-boot-update"


def _sudo(argv: list[str], stdin: bytes | None) -> str:
    prefix = [] if os.geteuid() == 0 else ["sudo", "-n"]
    done = subprocess.run([*prefix, *argv], input=stdin, capture_output=True, check=True)
    return done.stdout.decode().strip()


@contextlib.contextmanager
def _attached(image: Path) -> Iterator[str]:
    loop = _sudo(["losetup", "--find", "--show", "--partscan", str(image)], None)
    try:
        yield loop
    finally:
        _sudo(["losetup", "-d", loop], None)


@contextlib.contextmanager
def _root(loop: str, passphrase: str, mountpoint: Path) -> Iterator[Path]:
    _sudo(
        ["cryptsetup", "open", "--key-file", "-", f"{loop}p2", EXPORT_MAPPER], passphrase.encode()
    )
    try:
        mountpoint.mkdir(parents=True, exist_ok=True)
        _sudo(["mount", "-o", "ro", f"/dev/mapper/{EXPORT_MAPPER}", str(mountpoint)], None)
        try:
            yield mountpoint
        finally:
            _sudo(["umount", str(mountpoint)], None)
    finally:
        _sudo(["cryptsetup", "close", EXPORT_MAPPER], None)


def _export(spec: QemuSpec, root: Path) -> QemuSpec:
    initrd = _sudo(["find", str(root / "boot"), "-maxdepth", "1", "-name", "initrd.img-*"], None)
    exported = spec.work_dir / "initramfs-updated"
    _sudo(["install", "-m", "0644", max(initrd.splitlines()), str(exported)], None)
    onion = _sudo(["cat", str(root / keygen.ONION_STAGING_DIR / "hostname")], None)
    return dataclasses.replace(spec, initramfs_path=exported, onion_address=onion)


def update(spec: QemuSpec, flags: list[str]) -> QemuSpec:
    with _attached(spec.image_path) as loop:
        steps = [
            Step("name of the device", loop.removeprefix("/dev/")),
            Step("luksOpen", spec.passphrase),
        ]
        outcome = run_lim(
            ["--type", "boot-update", "--auto-confirm", *flags],
            main_path=MAIN_PATH,
            steps=steps,
            env={
                "PATH": os.environ["PATH"],
                "HOME": os.environ["HOME"],
                "LC_ALL": "C",
                "PYTHONUNBUFFERED": "1",
            },
            timeout=UPDATE_TIMEOUT,
        )
        if outcome.returncode != 0:
            raise AssertionError(f"lim --type boot-update failed:\n{outcome.output}")
        with _root(loop, spec.passphrase, spec.work_dir / "updated-root") as root:
            return _export(spec, root)
