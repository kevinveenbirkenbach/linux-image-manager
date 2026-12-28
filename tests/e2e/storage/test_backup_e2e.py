import os
from pathlib import Path

import pytest

from tests.e2e._dialog import Step
from tests.e2e.storage import _blockdev
from tests.e2e.storage._blockdev import OPEN, confirm, passphrase_after, select

pytestmark = _blockdev.ROOT_STORAGE

SOURCE_MIB = 8
DRIVE_MIB = 320


def _back_up(target: _blockdev.Drive, image_stem: Path) -> list[Step]:
    return [
        select(target),
        Step("Name of the new image file", image_stem),
        Step("Press Enter to start the copy", ""),
    ]


def _restore(target: _blockdev.Drive, image_stem: Path) -> list[Step]:
    return [select(target), Step("Name of the image file", image_stem), confirm(target)]


@pytest.fixture
def source(drives, tmp_path):
    backing = tmp_path / "source.img"
    backing.write_bytes(os.urandom(SOURCE_MIB * _blockdev.MIB))
    return drives(backing, partscan=False), backing


def test_backup_copies_the_device_bit_for_bit(source, lim, tmp_path):
    target, backing = source
    lim("backup", _back_up(target, tmp_path / "backup"))
    image = tmp_path / "backup.img"
    assert _blockdev.sha256(image) == _blockdev.sha256(backing)
    assert image.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    ("present", "refusal"),
    [("backup.img", "never overwrites a backup"), ("backup.img.part", "did not finish")],
)
def test_backup_never_overwrites_an_image(source, lim, tmp_path, present, refusal):
    kept = tmp_path / present
    kept.write_text("yesterday")
    with pytest.raises(AssertionError, match=refusal):
        lim("backup", _back_up(source[0], tmp_path / "backup")[:2])
    assert kept.read_text() == "yesterday"


def test_backup_into_a_full_folder_writes_nothing(source, lim, tmp_path):
    folder = tmp_path / "small"
    folder.mkdir()
    _blockdev.run(["mount", "-t", "tmpfs", "-o", "size=4m", "tmpfs", str(folder)], stdin_text=None)
    try:
        with pytest.raises(AssertionError, match="4 MiB free, the backup needs 8 MiB"):
            lim("backup", _back_up(source[0], folder / "backup")[:2])
        assert list(folder.iterdir()) == []
    finally:
        _blockdev.run(["umount", str(folder)], stdin_text=None)


def _encrypted_drive(drives, tmp_path: Path) -> tuple[_blockdev.Drive, Path]:
    backing = _blockdev.sparse(tmp_path / "drive.img", DRIVE_MIB)
    drive = drives(backing, partscan=True)
    _blockdev.partition(drive)
    _blockdev.luks_format(drive.partition_path)
    _blockdev.fill([drive.partition_path], _blockdev.written_on("yesterday"), profile="single")
    return drive, backing


def test_backup_of_a_mounted_drive_is_refused(drives, lim, tmp_path):
    drive, _ = _encrypted_drive(drives, tmp_path)
    lim("mount", [select(drive), passphrase_after(OPEN)])
    with pytest.raises(AssertionError, match="is already mounted"):
        lim("backup", [select(drive)])
    assert list(tmp_path.glob("backup*")) == []


def test_restore_brings_yesterdays_drive_back(drives, lim, tmp_path):
    drive, backing = _encrypted_drive(drives, tmp_path)
    yesterday = _blockdev.sha256(backing)
    lim("backup", _back_up(drive, tmp_path / "backup"))
    payload = (
        _blockdev.MEDIA / _blockdev.lasting_name(drive.partition_path) / _blockdev.PAYLOAD_NAME
    )
    lim("mount", [select(drive), passphrase_after(OPEN)])
    payload.write_text("deleted by mistake\n")
    lim("umount", [select(drive)])
    assert _blockdev.sha256(backing) != yesterday

    lim("restore", _restore(drive, tmp_path / "backup.img"))

    assert _blockdev.sha256(backing) == yesterday
    lim("mount", [select(drive), passphrase_after(OPEN)])
    assert payload.read_text() == _blockdev.written_on("yesterday")


def test_restore_onto_a_new_drive_keeps_the_name_of_the_old_one(drives, lim, tmp_path):
    old, _ = _encrypted_drive(drives, tmp_path)
    name = _blockdev.lasting_name(old.partition_path)
    lim("backup", _back_up(old, tmp_path / "backup"))
    new = drives(_blockdev.sparse(tmp_path / "new.img", DRIVE_MIB + 16), partscan=True)

    lim("restore", _restore(new, tmp_path / "backup"))

    lim("mount", [select(new), passphrase_after(OPEN)])
    payload = _blockdev.MEDIA / name / _blockdev.PAYLOAD_NAME
    assert payload.read_text() == _blockdev.written_on("yesterday")
    with pytest.raises(AssertionError, match=f"is a copy of {new.partition_path}"):
        lim("mount", [select(old)])


def test_a_refused_restore_writes_nothing(source, lim, tmp_path):
    target, backing = source
    before = _blockdev.sha256(backing)
    _blockdev.sparse(tmp_path / "big.img", SOURCE_MIB + 1)
    _blockdev.sparse(tmp_path / "fits.img", SOURCE_MIB)

    with pytest.raises(AssertionError, match="has room for"):
        lim("restore", _restore(target, tmp_path / "big")[:2])
    with pytest.raises(AssertionError, match="There is no file"):
        lim("restore", _restore(target, tmp_path / "missing")[:2])
    wrong_name = [*_restore(target, tmp_path / "fits")[:2], Step("Type the device name", "sda")]
    with pytest.raises(AssertionError, match="typed name is not"):
        lim("restore", wrong_name)

    assert _blockdev.sha256(backing) == before
