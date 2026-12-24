import stat
from pathlib import Path

import pytest

from lim.core import luks
from lim.storage import tables
from tests.e2e.storage import blockdev
from tests.e2e.storage.blockdev import passphrase_after, select

pytestmark = [*blockdev.ROOT_STORAGE, pytest.mark.usefixtures("boot_registry")]

DRIVE_MIB = 320


def _keyfile(luks_path: str) -> Path:
    return luks.LUKS_KEY_DIRECTORY / f"{blockdev.lasting_name(luks_path)}.keyfile"


def _add_key_step(luks_path: str):
    return passphrase_after(f"Running: cryptsetup luksAddKey {luks_path} {_keyfile(luks_path)}\n")


def _assert_registered_keyfile(luks_path: str) -> None:
    keyfile = _keyfile(luks_path)
    assert stat.S_IMODE(keyfile.stat().st_mode) & 0o077 == 0
    assert blockdev.unlocks_with_keyfile(luks_path, keyfile)
    crypttab = {row[0]: row[1:] for row in blockdev.table_rows(luks.CRYPTTAB_PATH)}
    uuid = blockdev.blkid(luks_path, "UUID")
    assert crypttab[blockdev.lasting_name(luks_path)] == [
        f"UUID={uuid}",
        str(keyfile),
        "luks,nofail",
    ]


def _assert_fstab_mounts(source: str, folder: Path) -> None:
    fstab = {row[0]: row[1:] for row in blockdev.table_rows(luks.FSTAB_PATH)}
    assert fstab[source] == [str(folder), "btrfs", f"defaults,{tables.SURVIVES_FSTAB}", "0", "2"]
    assert folder.is_dir()


def test_single_boot_registers_a_working_keyfile(drives, lim, tmp_path):
    target = drives(blockdev.sparse(tmp_path / "drive.img", DRIVE_MIB), partscan=True)
    blockdev.partition(target)
    blockdev.luks_format(target.partition_path)
    blockdev.fill([target.partition_path], "", profile="single")

    lim("single-boot", [select(target), _add_key_step(target.partition_path)])

    _assert_registered_keyfile(target.partition_path)
    name = blockdev.lasting_name(target.partition_path)
    _assert_fstab_mounts(blockdev.mapper_path(name), blockdev.MEDIA / name)
    assert blockdev.mappings(target) == []


def test_raid1_boot_registers_a_keyfile_per_drive(drives, lim, tmp_path):
    first = drives(blockdev.sparse(tmp_path / "first.img", DRIVE_MIB), partscan=False)
    second = drives(blockdev.sparse(tmp_path / "second.img", DRIVE_MIB), partscan=False)
    paths = [first.device.path, second.device.path]
    for path in paths:
        blockdev.luks_format(path)
    volume = blockdev.fill(paths, "", profile="raid1")

    lim("raid1-boot", [select(first), select(second), *map(_add_key_step, paths)])

    for path in paths:
        _assert_registered_keyfile(path)
    _assert_fstab_mounts(f"UUID={volume}", blockdev.MEDIA / f"encrypteddrive-{volume}")
