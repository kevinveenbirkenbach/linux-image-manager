import errno
import os
import re
from pathlib import Path

import pytest

from tests.e2e.storage import _blockdev
from tests.e2e.storage._blockdev import (
    confirm,
    new_passphrase,
    passphrase_after,
    select,
)

pytestmark = _blockdev.ROOT_STORAGE

DRIVE_MIB = 1200
PAYLOAD = "mirrored by btrfs raid1\n"


def _profiles(mount_path: Path) -> list[str]:
    report = _blockdev.run(["btrfs", "filesystem", "df", str(mount_path)], stdin_text=None).stdout
    return [line.split(":")[0] for line in report.splitlines()]


def _member_count(mount_path: Path) -> int:
    report = _blockdev.run(["btrfs", "filesystem", "show", str(mount_path)], stdin_text=None).stdout
    return sum(1 for line in report.splitlines() if line.strip().startswith("devid"))


def _assert_refused_while_in_use(lim, target: _blockdev.Drive, named_by_btrfs: str) -> None:
    disk = target.device.path
    if _blockdev.mapper_path(_blockdev.lasting_name(disk)) == named_by_btrfs:
        refusal = f"{disk} is already mounted, so it is in use."
    else:
        refusal = f"{disk} is not free ({os.strerror(errno.EBUSY)})."
    with pytest.raises(AssertionError, match=re.escape(refusal)):
        lim("single", [select(target)])


def test_raid1_mirrors_data_over_two_encrypted_drives(drives, lim, tmp_path):
    first = drives(_blockdev.sparse(tmp_path / "first.img", DRIVE_MIB), partscan=False)
    second = drives(_blockdev.sparse(tmp_path / "second.img", DRIVE_MIB), partscan=False)

    lim(
        "raid1",
        [
            select(first),
            select(second),
            confirm(first),
            confirm(second),
            *new_passphrase(),
        ],
    )
    for target in (first, second):
        assert _blockdev.attempt(["cryptsetup", "isLuks", target.device.path]).returncode == 0
    names = [_blockdev.lasting_name(target.device.path) for target in (first, second)]
    volume = _blockdev.lasting_name(_blockdev.mapper_path(names[0]))
    folder = _blockdev.MEDIA / volume
    assert os.path.ismount(folder)
    assert _member_count(folder) == 2
    assert "Data, RAID1" in _profiles(folder)
    assert "Metadata, RAID1" in _profiles(folder)
    findmnt = ["findmnt", "-no", "SOURCE", str(folder)]
    named_by_btrfs = _blockdev.run(findmnt, stdin_text=None).stdout.strip()
    assert named_by_btrfs in map(_blockdev.mapper_path, names)
    for target in (first, second):
        _assert_refused_while_in_use(lim, target, named_by_btrfs)

    payload = folder / "payload.txt"
    payload.write_text(PAYLOAD)
    lim("umount", [select(second)])
    assert [_blockdev.mappings(target) for target in (first, second)] == [[], []]

    with pytest.raises(AssertionError, match="1 of 2 disks of this RAID1 are open"):
        lim("mount", [select(second), passphrase_after("Running: cryptsetup luksOpen")])
    lim("mount", [select(first), passphrase_after("Running: cryptsetup luksOpen")])

    assert payload.read_text() == PAYLOAD
