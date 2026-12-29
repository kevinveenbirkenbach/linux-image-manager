import shutil

import pytest

from tests.e2e.storage import _blockdev
from tests.e2e.storage._blockdev import OPEN, passphrase_after, select

GROUP_TOOLS = ("pvcreate", "vgcreate", "lvcreate", "vgchange")
OPENED = "lim-e2e-opened"

pytestmark = _blockdev.ROOT_STORAGE


@pytest.fixture
def without_a_file_system(drives, tmp_path):
    drive = drives(_blockdev.sparse(tmp_path / "empty.img", 64), partscan=False)
    _blockdev.luks_format(drive.device.path)
    _blockdev.luks_open(drive.device.path, OPENED)
    _blockdev.overwrite_head(_blockdev.mapper_path(OPENED), bytes(_blockdev.MIB))
    return drive


@pytest.fixture
def group(without_a_file_system, tmp_path):
    missing = [tool for tool in GROUP_TOOLS if shutil.which(tool) is None]
    if missing:
        pytest.skip(f"needs {', '.join(missing)}")
    name = f"lim-e2e-{without_a_file_system.device.name}"
    opened = _blockdev.mapper_path(OPENED)
    try:
        for argv in (
            ["pvcreate", opened],
            ["vgcreate", name, opened],
            ["lvcreate", "--name", "data", "--size", "16M", "--yes", name],
            ["mkfs.btrfs", "--mixed", f"/dev/{name}/data"],
        ):
            _blockdev.run(argv, stdin_text=None)
        yield name
    finally:
        _blockdev.attempt(["umount", str(tmp_path / "data")])
        _blockdev.attempt(["vgchange", "--activate", "n", name])


def test_umount_closes_a_disk_without_a_file_system(lim, without_a_file_system):
    lim("umount", [select(without_a_file_system)])
    assert _blockdev.mappings(without_a_file_system) == []


def test_umount_closes_a_volume_group_and_keeps_its_files(lim, without_a_file_system, group):
    _blockdev.run(["udevadm", "settle"], stdin_text=None)
    lim("umount", [select(without_a_file_system)])
    assert _blockdev.nodes(without_a_file_system) == [without_a_file_system.device.path]

    _blockdev.luks_open(without_a_file_system.device.path, OPENED)
    _blockdev.run(["vgchange", "--activate", "y", group], stdin_text=None)
    assert _blockdev.blkid(f"/dev/{group}/data", "TYPE") == "btrfs"


def test_umount_leaves_a_logical_volume_that_is_in_use(lim, without_a_file_system, group, tmp_path):
    folder = tmp_path / "data"
    folder.mkdir()
    _blockdev.run(["mount", f"/dev/{group}/data", str(folder)], stdin_text=None)
    (folder / _blockdev.PAYLOAD_NAME).write_text("before\n")
    volume = _blockdev.run(
        ["findmnt", "-no", "SOURCE", str(folder)], stdin_text=None
    ).stdout.strip()

    with pytest.raises(AssertionError, match=f"the logical volume {volume} on it is in use"):
        lim("umount", [select(without_a_file_system)])

    (folder / _blockdev.PAYLOAD_NAME).write_text("after\n")
    _blockdev.run(["umount", str(folder)], stdin_text=None)
    lim("umount", [select(without_a_file_system)])
    assert _blockdev.mappings(without_a_file_system) == []


@pytest.mark.usefixtures("group")
def test_a_refused_mount_locks_the_disk_again(lim, without_a_file_system):
    lim("umount", [select(without_a_file_system)])
    with pytest.raises(AssertionError, match="lim found no file system on") as refused:
        lim("mount", [select(without_a_file_system), passphrase_after(OPEN)])
    _blockdev.run(["udevadm", "settle"], stdin_text=None)
    assert _blockdev.mappings(without_a_file_system) == [], refused.value
