import lzma
from pathlib import Path

import pytest

from tests.e2e.image import _answers, _blockdev, _prerequisites
from tests.e2e.image.source import _artifacts
from tests.e2e.image.source import _raspios as raspios

pytestmark = [pytest.mark.e2e_root, _prerequisites.root_tools(), _prerequisites.raspberry_chroot()]

IMAGE = ["--type", "image"]
ZERO_BLOCK = 64 * _artifacts.SECTOR
ZERO_BLOCKS = 2048
OLD_FILE = b"file of the system before\n"
GPT_MAGIC = b"EFI PART"
BACKUP_TABLE_SIZE = 33 * _artifacts.SECTOR


@pytest.fixture
def image(bench, tmp_path):
    content = raspios.image_xz(tmp_path / "raspios.img.xz", tmp_path, ()).read_bytes()
    bench.world.publish_disk(content, content)
    return lzma.decompress(content)


def _read(device, offset, size):
    with Path(device).open("rb") as disk:
        disk.seek(offset)
        return disk.read(size)


def _has_backup_table(device):
    size = int(_blockdev.value(["blockdev", "--getsize64", device]))
    return GPT_MAGIC in _read(device, size - BACKUP_TABLE_SIZE, BACKUP_TABLE_SIZE)


def _write_old_system(device, offsets):
    _blockdev.run(["sfdisk", device], b"label: gpt\nsize=16M\n").check_returncode()
    with Path(device).open("r+b") as disk:
        for offset in offsets:
            disk.seek(offset)
            disk.write(OLD_FILE)
    if not _has_backup_table(device):
        pytest.fail("sfdisk wrote no backup table at the end of the disk")


def test_the_image_replaces_the_system_that_was_on_the_disk(bench, target, image):
    zeros_end = ZERO_BLOCKS * ZERO_BLOCK
    assert len(image) < zeros_end - ZERO_BLOCK
    _write_old_system(target, (zeros_end - ZERO_BLOCK, zeros_end))
    beyond = _read(target, zeros_end, ZERO_BLOCK)

    outcome = bench.run(IMAGE, _answers.raspios_image(target, str(ZERO_BLOCKS)))

    assert outcome.returncode == 0, outcome.output
    assert bench.world.downloaded() == [bench.world.disk_image]
    assert _read(target, 0, len(image)) == image
    assert _read(target, len(image), zeros_end - len(image)).strip(b"\0") == b""
    assert _read(target, zeros_end, ZERO_BLOCK) == beyond
    assert not _has_backup_table(target)


def test_image_refuses_to_encrypt_it_and_names_the_way_that_can(bench, target):
    bench.world.publish_disk(b"image\n", b"image\n")
    outcome = bench.run(IMAGE, _answers.encrypted_raspios_image(target))
    assert outcome.returncode == 1, outcome.output
    assert "Use lim --type guided, which can" in outcome.output
    assert bench.world.downloaded() == []
    assert _blockdev.is_untouched(target)
