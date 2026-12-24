import os
import subprocess

import pytest

from lim.core import ui, write_plan
from lim.core.errors import LimError
from lim.storage import single_drive
from tests.e2e.dialog import Step
from tests.e2e.storage import blockdev
from tests.e2e.storage.blockdev import confirm, passphrase_after, select

pytestmark = blockdev.ROOT_STORAGE

DRIVE_MIB = 320
SWAP_MIB = 8
PAYLOAD = "written through lim mount\n"
OPEN = "Running: cryptsetup luksOpen"


def test_single_drive_keeps_data_across_mount_cycles(drives, lim, tmp_path):
    target = drives(blockdev.sparse(tmp_path / "drive.img", DRIVE_MIB), partscan=True)

    lim(
        "single",
        [
            select(target),
            confirm(target),
            Step("overwritten with zeros", ""),
            passphrase_after("Running: cryptsetup -v -y luksFormat"),
            passphrase_after(OPEN),
        ],
    )
    assert blockdev.attempt(["cryptsetup", "isLuks", target.partition_path]).returncode == 0
    name = blockdev.lasting_name(target.partition_path)
    folder = blockdev.MEDIA / name
    assert blockdev.blkid(blockdev.mapper_path(name), "TYPE") == "btrfs"
    assert os.path.ismount(folder)

    lim("umount", [select(target)])
    assert blockdev.mappings(target) == []

    lim("mount", [select(target), passphrase_after(OPEN)])
    payload = folder / "payload.txt"
    payload.write_text(PAYLOAD)
    lim("umount", [select(target)])
    assert not os.path.ismount(folder)

    lim("mount", [select(target), passphrase_after(OPEN)])
    assert payload.read_text() == PAYLOAD
    lim("umount", [select(target)])

    assert not os.path.ismount(folder)
    assert blockdev.mappings(target) == []


def test_a_drive_swapped_in_after_the_plan_keeps_its_data(drives, monkeypatch, tmp_path):
    target = drives(blockdev.sparse(tmp_path / "chosen.img", SWAP_MIB), partscan=False)
    other = tmp_path / "other.img"
    other.write_bytes(b"precious" * (SWAP_MIB * blockdev.MIB // 8))
    before = blockdev.sha256(other)

    def reply(question: str) -> str:
        if "Type the device name" in question:
            blockdev.swap(target, other)
        return target.device.name

    monkeypatch.setattr(ui, "ask", reply)
    with pytest.raises(LimError, match="no longer the disk you confirmed"):
        single_drive.setup()
    assert blockdev.sha256(other) == before


def test_a_confirmed_drive_gives_its_name_to_no_other(drives, monkeypatch, tmp_path):
    target = drives(blockdev.sparse(tmp_path / "chosen.img", SWAP_MIB), partscan=False)
    other = blockdev.sparse(tmp_path / "other.img", SWAP_MIB)
    monkeypatch.setattr(ui, "ask", lambda _question: target.device.name)

    write_plan.confirm_plan(target.device, write_plan.ERASES_DEVICE)
    with pytest.raises(subprocess.CalledProcessError) as refused:
        blockdev.swap(target, other)
    assert refused.value.cmd == ["losetup", "--partscan", target.device.path, str(other)]
