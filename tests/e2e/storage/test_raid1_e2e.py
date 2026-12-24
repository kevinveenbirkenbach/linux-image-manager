import os
from pathlib import Path

import pytest

from tests.e2e.storage import blockdev
from tests.e2e.storage.blockdev import confirm, passphrase_after, select

pytestmark = blockdev.ROOT_STORAGE

DRIVE_MIB = 1200
PAYLOAD = "mirrored by btrfs raid1\n"


def _profiles(mount_path: Path) -> list[str]:
    report = blockdev.run(["btrfs", "filesystem", "df", str(mount_path)], stdin_text=None).stdout
    return [line.split(":")[0] for line in report.splitlines()]


def _member_count(mount_path: Path) -> int:
    report = blockdev.run(["btrfs", "filesystem", "show", str(mount_path)], stdin_text=None).stdout
    return sum(1 for line in report.splitlines() if line.strip().startswith("devid"))


def _assert_refused_while_in_use(lim, target: blockdev.Drive) -> None:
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
    names = [blockdev.lasting_name(target.device.path) for target in (first, second)]
    volume = blockdev.lasting_name(blockdev.mapper_path(names[0]))
    folder = blockdev.MEDIA / volume
    assert os.path.ismount(folder)
    assert _member_count(folder) == 2
    assert "Data, RAID1" in _profiles(folder)
    assert "Metadata, RAID1" in _profiles(folder)
    _assert_refused_while_in_use(lim, first)
    _assert_refused_while_in_use(lim, second)

    payload = folder / "payload.txt"
    payload.write_text(PAYLOAD)
    lim("umount", [select(second)])
    assert [blockdev.mappings(target) for target in (first, second)] == [[], []]

    with pytest.raises(AssertionError, match="1 of 2 disks of this RAID1 are open"):
        lim("mount", [select(second), passphrase_after("Running: cryptsetup luksOpen")])
    lim("mount", [select(first), passphrase_after("Running: cryptsetup luksOpen")])

    assert payload.read_text() == PAYLOAD
