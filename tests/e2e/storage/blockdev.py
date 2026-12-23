import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from lim.core.device import Device
from lim.storage.common import StorageTarget
from tests.e2e.dialog import Step

MIB = 1024 * 1024
TOOL_TIMEOUT_SECONDS = 120
THROWAWAY_LUKS_PHRASE = "lim-e2e-luks-phrase"
GPT_ONE_PARTITION_INPUT = "g\nn\n\n\n\nw\n"
ROOT_TOOLS = (
    "losetup",
    "cryptsetup",
    "mkfs.btrfs",
    "btrfs",
    "fdisk",
    "blkid",
    "lsblk",
    "dd",
    "mount",
    "umount",
    "udevadm",
)

ROOT_STORAGE = [
    pytest.mark.e2e_root,
    pytest.mark.skipif(
        os.geteuid() != 0 or any(shutil.which(tool) is None for tool in ROOT_TOOLS),
        reason=f"needs root and {', '.join(ROOT_TOOLS)}",
    ),
]


def run(argv: list[str], *, stdin_text: str | None) -> subprocess.CompletedProcess:
    return subprocess.run(
        argv,
        input=stdin_text,
        capture_output=True,
        text=True,
        check=True,
        timeout=TOOL_TIMEOUT_SECONDS,
    )


def attempt(argv: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        argv, capture_output=True, text=True, check=False, timeout=TOOL_TIMEOUT_SECONDS
    )


def sparse(path: Path, size_mib: int) -> Path:
    with path.open("wb") as handle:
        handle.truncate(size_mib * MIB)
    return path


def attach(backing: Path, *, partscan: bool) -> StorageTarget:
    argv = ["losetup", "--find", "--show"]
    if partscan:
        argv.append("--partscan")
    device_path = run([*argv, str(backing)], stdin_text=None).stdout.strip()
    return StorageTarget(Device(Path(device_path).name))


def swap(target: StorageTarget, backing: Path) -> None:
    run(["udevadm", "settle"], stdin_text=None)
    run(["losetup", "--detach", target.device.path], stdin_text=None)
    run(["losetup", target.device.path, str(backing)], stdin_text=None)


def release_all(targets: list[StorageTarget]) -> None:
    for target in targets:
        if os.path.ismount(target.mount_path):
            attempt(["umount", target.mount_path])
    for target in targets:
        if Path(target.mapper_path).exists():
            attempt(["cryptsetup", "close", target.mapper_name])
    for target in targets:
        attempt(["losetup", "--detach", target.device.path])
        mount_dir = Path(target.mount_path)
        if mount_dir.is_dir() and not os.path.ismount(mount_dir):
            mount_dir.rmdir()
    attempt(["btrfs", "device", "scan", "--forget"])


def partition(target: StorageTarget) -> None:
    run(["fdisk", target.device.path], stdin_text=GPT_ONE_PARTITION_INPUT)


def luks_format(device_path: str) -> None:
    run(
        [
            "cryptsetup",
            "luksFormat",
            "--batch-mode",
            "--pbkdf",
            "pbkdf2",
            "--pbkdf-force-iterations",
            "1000",
            device_path,
        ],
        stdin_text=f"{THROWAWAY_LUKS_PHRASE}\n",
    )


def luks_open(device_path: str, mapper_name: str) -> None:
    run(["cryptsetup", "open", device_path, mapper_name], stdin_text=f"{THROWAWAY_LUKS_PHRASE}\n")


def unlocks_with_keyfile(device_path: str, keyfile: Path) -> bool:
    argv = ["cryptsetup", "open", "--test-passphrase", "--key-file", str(keyfile), device_path]
    return attempt(argv).returncode == 0


def blkid(path: str, tag: str) -> str:
    return run(["blkid", "-s", tag, "-o", "value", path], stdin_text=None).stdout.strip()


def table_rows(path: Path) -> list[list[str]]:
    return [
        line.split()
        for line in path.read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def select(target: StorageTarget) -> Step:
    return Step("name of the device: /dev/", target.device.name)


def confirm(target: StorageTarget) -> Step:
    return Step("Type the device name", target.device.name)


def passphrase_after(marker: str) -> Step:
    return Step(marker, THROWAWAY_LUKS_PHRASE)
