import os
from pathlib import Path

import pytest

from tests.e2e.dialog import MAIN_PATH, Step
from tests.e2e.storage import blockdev
from tests.e2e.storage.blockdev import passphrase_after, select
from tests.e2e.storage.dialogue import lim_env, lim_ok

pytestmark = [pytest.mark.e2e_root, blockdev.requires_root_storage]

DRIVE_MIB = 320
PAYLOAD = "written through lim mount\n"
OPEN = "Running: cryptsetup luksOpen"


def _lim(env, command, steps):
    lim_ok(main_path=MAIN_PATH, command=command, steps=steps, env=env)


def test_single_drive_keeps_data_across_mount_cycles(drives, tmp_path):
    target = drives(blockdev.sparse(tmp_path / "drive.img", DRIVE_MIB), partscan=True)
    env = lim_env(tmp_path)

    _lim(
        env,
        "single",
        [
            select(target),
            Step("overwritten with zeros", ""),
            passphrase_after("Running: cryptsetup -v -y luksFormat"),
            passphrase_after(OPEN),
        ],
    )
    assert blockdev.attempt(["cryptsetup", "isLuks", target.partition_path]).returncode == 0
    assert blockdev.blkid(target.mapper_path, "TYPE") == "btrfs"
    assert os.path.ismount(target.mount_path)

    _lim(env, "umount", [select(target)])
    assert not Path(target.mapper_path).exists()

    _lim(env, "mount", [select(target), passphrase_after(OPEN)])
    payload = Path(target.mount_path) / "payload.txt"
    payload.write_text(PAYLOAD)
    _lim(env, "umount", [select(target)])
    assert not os.path.ismount(target.mount_path)

    _lim(env, "mount", [select(target), passphrase_after(OPEN)])
    assert payload.read_text() == PAYLOAD
    _lim(env, "umount", [select(target)])

    assert not os.path.ismount(target.mount_path)
    assert not Path(target.mapper_path).exists()
