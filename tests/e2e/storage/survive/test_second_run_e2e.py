import os
from pathlib import Path

import pytest

from lim.core import luks
from lim.storage import tables
from tests.e2e.storage import _blockdev
from tests.e2e.storage._blockdev import ADD_KEY, OPEN, passphrase_after, select

pytestmark = _blockdev.BOOT_STORAGE


def test_a_second_single_boot_changes_nothing(lim, single, state):
    drive = single("drive")
    lim("single-boot", [select(drive), passphrase_after(ADD_KEY)])
    before = state([drive], [drive.partition_path])

    lim("single-boot", [select(drive)])

    assert state([drive], [drive.partition_path]) == before


def test_a_second_raid1_boot_changes_nothing(lim, pair, state):
    paths = [member.device.path for member in pair]
    steps = [select(member) for member in pair]
    lim("raid1-boot", [*steps, *(passphrase_after(ADD_KEY) for _ in pair)])
    before = state(pair, paths)

    lim("raid1-boot", steps)
    lim("raid1-boot", steps[::-1])

    assert state(pair, paths) == before


def test_single_boot_leaves_a_mounted_drive_mounted(lim, single):
    drive = single("drive")
    folder = _blockdev.MEDIA / _blockdev.lasting_name(drive.partition_path)
    lim("mount", [select(drive), passphrase_after(OPEN)])
    with (folder / "open-file").open("w") as handle:
        lim("single-boot", [select(drive), passphrase_after(ADD_KEY)])
        handle.write("still writable")
    assert (folder / "open-file").read_text() == "still writable"
    assert os.path.ismount(folder)


def _assert_mounted_read_only(lim, drive: _blockdev.Drive, folder: Path) -> None:
    lim("mount", [select(drive), passphrase_after(OPEN)])
    assert (folder / _blockdev.PAYLOAD_NAME).read_text() == _blockdev.written_on("drive")
    assert os.statvfs(folder).f_flag & os.ST_RDONLY
    lim("umount", [select(drive)])


def test_mount_uses_the_folder_and_the_options_of_the_registered_line(lim, single, tmp_path):
    drive = single("drive")
    lim("single-boot", [select(drive), passphrase_after(ADD_KEY)])
    folder = tmp_path / "data"
    rows = [
        [row[0], str(folder), row[2], f"ro,{row[3]}", *row[4:]]
        for row in _blockdev.table_rows(luks.FSTAB_PATH)
    ]
    luks.FSTAB_PATH.write_text("".join(f"{' '.join(row)}\n" for row in rows))
    _assert_mounted_read_only(lim, drive, folder)


def test_a_line_with_the_label_of_the_drive_counts_once_it_names_the_uuid(
    lim, single, state, tmp_path
):
    drive = single("drive")
    _blockdev.luks_open(drive.partition_path, "lim-e2e-opened")
    opened = _blockdev.mapper_path("lim-e2e-opened")
    _blockdev.run(["btrfs", "filesystem", "label", opened, "lim e2e"], stdin_text=None)
    by_uuid = f"UUID={_blockdev.blkid(opened, 'UUID')}"
    _blockdev.run(["cryptsetup", "close", "lim-e2e-opened"], stdin_text=None)
    folder = tmp_path / "data"
    text = luks.FSTAB_PATH.read_text()
    luks.FSTAB_PATH.write_text(f"{text}LABEL=lim\\040e2e {folder} btrfs ro 0 2\n")
    before = state([drive], [drive.partition_path])

    with pytest.raises(AssertionError, match=f"write {by_uuid} as its first field"):
        lim("single-boot", [select(drive), passphrase_after(ADD_KEY)])
    assert state([drive], [drive.partition_path]) == before

    luks.FSTAB_PATH.write_text(f"{text}{by_uuid} {folder} btrfs ro 0 2\n")
    lim("single-boot", [select(drive), passphrase_after(ADD_KEY)])
    line = [by_uuid, str(folder), "btrfs", f"ro,{tables.SURVIVES_FSTAB}", "0", "2"]
    assert _blockdev.table_rows(luks.FSTAB_PATH)[-1] == line
    _assert_mounted_read_only(lim, drive, folder)


def test_mount_and_umount_twice_change_nothing_the_second_time(lim, single, state):
    drive = single("drive")
    closed = state([drive], [drive.partition_path])
    lim("mount", [select(drive), passphrase_after(OPEN)])
    mounted = state([drive], [drive.partition_path])
    assert mounted["mounts"] == [[f"/media/{_blockdev.lasting_name(drive.partition_path)}"]]

    assert "Already mounted" in lim("mount", [select(drive)]).output
    assert state([drive], [drive.partition_path]) == mounted

    lim("umount", [select(drive)])
    assert "nothing to do" in lim("umount", [select(drive)]).output
    after = state([drive], [drive.partition_path])
    assert {**after, "folders": closed["folders"]} == closed


@pytest.mark.parametrize("command", ["single", "raid1"])
def test_a_second_set_up_of_an_encrypted_drive_is_refused(lim, single, tmp_path, command):
    drive = single("drive")
    before = _blockdev.sha256(tmp_path / "drive.img")

    with pytest.raises(AssertionError, match="already holds an encrypted volume"):
        lim(command, [select(drive)])

    assert _blockdev.sha256(tmp_path / "drive.img") == before


def test_single_boot_refuses_one_half_of_a_raid1_and_raid1_boot_two_singles(
    lim, pair, single, state
):
    paths = [member.device.path for member in pair]
    before = state(pair, paths)
    with pytest.raises(AssertionError, match=r"has 2 disk\(s\)"):
        lim("single-boot", [select(pair[0]), passphrase_after(ADD_KEY)])
    assert state(pair, paths) == before

    singles = [single("one"), single("two")]
    paths = [drive.partition_path for drive in singles]
    before = state(singles, paths)
    steps = [select(drive) for drive in singles]
    with pytest.raises(AssertionError, match=r"has 1 disk\(s\)"):
        lim("raid1-boot", [*steps, *(passphrase_after(ADD_KEY) for _ in singles)])
    assert state(singles, paths) == before
