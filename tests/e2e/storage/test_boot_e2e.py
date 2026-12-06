import stat
from pathlib import Path

import pytest

from lim.core import luks
from lim.storage.common import StorageTarget
from tests.e2e.dialog import MAIN_PATH
from tests.e2e.storage import blockdev
from tests.e2e.storage.blockdev import passphrase_after, select
from tests.e2e.storage.dialogue import lim_env, lim_ok

pytestmark = [
    pytest.mark.e2e_root,
    blockdev.requires_root_storage,
    pytest.mark.usefixtures("boot_registry"),
]

DRIVE_MIB = 64


def _keyfile(target: StorageTarget) -> Path:
    return luks.LUKS_KEY_DIRECTORY / f"{target.mapper_name}.keyfile"


def _add_key_step(luks_path: str, target: StorageTarget):
    return passphrase_after(f"Running: cryptsetup luksAddKey {luks_path} {_keyfile(target)}\n")


def _assert_registered_keyfile(target: StorageTarget, luks_path: str) -> None:
    keyfile = _keyfile(target)
    assert stat.S_IMODE(keyfile.stat().st_mode) & 0o077 == 0
    assert blockdev.unlocks_with_keyfile(luks_path, keyfile)
    crypttab = {row[0]: row[1:] for row in blockdev.table_rows(luks.CRYPTTAB_PATH)}
    uuid = blockdev.blkid(luks_path, "UUID")
    assert crypttab[target.mapper_name][:2] == [f"UUID={uuid}", str(keyfile)]


def _assert_fstab_mounts(target: StorageTarget) -> None:
    fstab = {row[0]: row[1:] for row in blockdev.table_rows(luks.FSTAB_PATH)}
    assert fstab[target.mapper_path][:2] == [target.mount_path, "btrfs"]


def test_single_boot_registers_a_working_keyfile(drives, tmp_path):
    target = drives(blockdev.sparse(tmp_path / "drive.img", DRIVE_MIB), partscan=True)
    blockdev.partition(target)
    blockdev.luks_format(target.partition_path)

    lim_ok(
        main_path=MAIN_PATH,
        command="single-boot",
        steps=[select(target), _add_key_step(target.partition_path, target)],
        env=lim_env(tmp_path),
    )

    _assert_registered_keyfile(target, target.partition_path)
    _assert_fstab_mounts(target)


def test_raid1_boot_registers_a_keyfile_per_drive(drives, tmp_path):
    first = drives(blockdev.sparse(tmp_path / "first.img", DRIVE_MIB), partscan=False)
    second = drives(blockdev.sparse(tmp_path / "second.img", DRIVE_MIB), partscan=False)
    for target in (first, second):
        blockdev.luks_format(target.device.path)

    lim_ok(
        main_path=MAIN_PATH,
        command="raid1-boot",
        steps=[
            select(first),
            select(second),
            _add_key_step(first.device.path, first),
            _add_key_step(second.device.path, second),
        ],
        env=lim_env(tmp_path),
    )

    for target in (first, second):
        _assert_registered_keyfile(target, target.device.path)
    _assert_fstab_mounts(first)
    assert Path(first.mount_path).is_dir()
