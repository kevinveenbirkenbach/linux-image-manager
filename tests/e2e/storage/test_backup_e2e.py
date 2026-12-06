import os

from tests.e2e.dialog import Step
from tests.e2e.storage import blockdev
from tests.e2e.storage.blockdev import select

pytestmark = blockdev.ROOT_STORAGE

SOURCE_MIB = 8


def test_backup_copies_the_device_bit_for_bit(drives, lim, tmp_path):
    source = tmp_path / "source.img"
    source.write_bytes(os.urandom(SOURCE_MIB * blockdev.MIB))
    target = drives(source, partscan=False)
    image_stem = tmp_path / "backup"

    lim(
        "backup",
        [
            select(target),
            Step("backup image path", image_stem),
            Step("Please confirm", ""),
        ],
    )

    assert blockdev.sha256(image_stem.with_suffix(".img")) == blockdev.sha256(source)
