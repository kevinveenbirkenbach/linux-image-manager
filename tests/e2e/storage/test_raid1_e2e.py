import os
from pathlib import Path

import pytest

from lim.storage.common import StorageTarget
from tests.e2e.storage import blockdev
from tests.e2e.storage.blockdev import confirm, passphrase_after, select

pytestmark = blockdev.ROOT_STORAGE

DRIVE_MIB = 1200
PAYLOAD = "mirrored by btrfs raid1\n"


def _profiles(mount_path: str) -> list[str]:
    report = blockdev.run(["btrfs", "filesystem", "df", mount_path], stdin_text=None).stdout
    return [line.split(":")[0] for line in report.splitlines()]


def _member_count(mount_path: str) -> int:
    report = blockdev.run(["btrfs", "filesystem", "show", mount_path], stdin_text=None).stdout
    return sum(1 for line in report.splitlines() if line.strip().startswith("devid"))


def _assert_refused_while_in_use(lim, target: StorageTarget) -> None:
    refusal = f"{target.device.path} is (not free|allready mounted)"
    with pytest.raises(AssertionError, match=refusal):
        lim("single", [select(target)])


def test_raid1_mirrors_data_over_two_encrypted_drives(drives, lim, tmp_path):
    first = drives(blockdev.sparse(tmp_path / "first.img", DRIVE_MIB), partscan=False)
    second = drives(blockdev.sparse(tmp_path / "second.img", DRIVE_MIB), partscan=False)

    lim(
        "raid1",
        [
            select(first),
            select(second),
            confirm(first),
            confirm(second),
            passphrase_after(f"Running: cryptsetup luksFormat {first.device.path}\n"),
            passphrase_after(f"Running: cryptsetup luksFormat {second.device.path}\n"),
            passphrase_after(f"Running: cryptsetup luksOpen {first.device.path} "),
            passphrase_after(f"Running: cryptsetup luksOpen {second.device.path} "),
        ],
    )
    for target in (first, second):
        assert blockdev.attempt(["cryptsetup", "isLuks", target.device.path]).returncode == 0
    assert os.path.ismount(first.mount_path)
    assert _member_count(first.mount_path) == 2
    assert "Data, RAID1" in _profiles(first.mount_path)
    assert "Metadata, RAID1" in _profiles(first.mount_path)
    _assert_refused_while_in_use(lim, first)
    _assert_refused_while_in_use(lim, second)

    payload = Path(first.mount_path) / "payload.txt"
    payload.write_text(PAYLOAD)
    blockdev.run(["umount", first.mount_path], stdin_text=None)
    for target in (first, second):
        blockdev.run(["cryptsetup", "close", target.mapper_name], stdin_text=None)
    for target in (first, second):
        blockdev.luks_open(target.device.path, target.mapper_name)
    blockdev.run(["btrfs", "device", "scan"], stdin_text=None)
    blockdev.run(["mount", first.mapper_path, first.mount_path], stdin_text=None)

    assert payload.read_text() == PAYLOAD
