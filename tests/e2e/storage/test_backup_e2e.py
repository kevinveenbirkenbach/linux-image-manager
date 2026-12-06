import os

import pytest

from tests.e2e.dialog import MAIN_PATH, Step
from tests.e2e.storage import blockdev
from tests.e2e.storage.blockdev import select
from tests.e2e.storage.dialogue import lim_env, lim_ok

pytestmark = [pytest.mark.e2e_root, blockdev.requires_root_storage]

SOURCE_MIB = 8


def test_backup_copies_the_device_bit_for_bit(drives, tmp_path):
    source = tmp_path / "source.img"
    source.write_bytes(os.urandom(SOURCE_MIB * blockdev.MIB))
    target = drives(source, partscan=False)
    image_stem = tmp_path / "backup"

    lim_ok(
        main_path=MAIN_PATH,
        command="backup",
        steps=[
            select(target),
            Step("backup image path", image_stem),
            Step("Please confirm", ""),
        ],
        env=lim_env(tmp_path),
    )

    assert blockdev.sha256(image_stem.with_suffix(".img")) == blockdev.sha256(source)
