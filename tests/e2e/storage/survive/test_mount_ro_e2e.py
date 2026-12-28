from pathlib import Path

import pytest

from lim.core import luks
from tests.e2e.storage import _blockdev
from tests.e2e.storage._blockdev import OPEN, passphrase_after, select

pytestmark = _blockdev.BOOT_STORAGE

MAPPER = "lim-e2e-ro"
BY_ID = Path("/dev/disk/by-id") / MAPPER
CRYPTTAB_SOURCES = [
    "UUID={luks}",
    "PARTUUID={part}",
    "/dev/disk/by-uuid/{luks}",
    "/dev/disk/by-partuuid/{part}",
    str(BY_ID),
]
FSTAB_SOURCES = [
    f"/dev/mapper/{MAPPER}",
    "UUID={fs}",
    'UUID="{fs}"',
    "/dev/disk/by-uuid/{fs}",
]


@pytest.fixture
def known(drives, tmp_path):
    drive = drives(_blockdev.sparse(tmp_path / "drive.img", 320), partscan=True)
    _blockdev.partition(drive)
    partition = drive.partition_path
    _blockdev.luks_format(partition)
    names = {
        "fs": _blockdev.fill([partition], "kept\n", profile="single"),
        "luks": _blockdev.blkid(partition, "UUID"),
        "part": _blockdev.blkid(partition, "PARTUUID"),
    }
    BY_ID.parent.mkdir(exist_ok=True)
    BY_ID.unlink(missing_ok=True)
    BY_ID.symlink_to(partition)
    yield drive, names
    BY_ID.unlink()


@pytest.mark.parametrize("disk", CRYPTTAB_SOURCES)
def test_mount_of_a_disk_whose_line_says_ro_mounts_it_read_only(known, lim, tmp_path, disk):
    drive, names = known
    folder = tmp_path / "data"
    luks.CRYPTTAB_PATH.write_text(f"{MAPPER} {disk.format(**names)} none luks\n")

    for source in FSTAB_SOURCES:
        luks.FSTAB_PATH.write_text(f"{source.format(**names)} {folder} btrfs ro 0 2\n")
        lim("mount", [select(drive), passphrase_after(OPEN)])
        options = _blockdev.run(["findmnt", "-rno", "OPTIONS", str(folder)], stdin_text=None).stdout
        assert options.split(",")[0] == "ro", source
        lim("umount", [select(drive)])
