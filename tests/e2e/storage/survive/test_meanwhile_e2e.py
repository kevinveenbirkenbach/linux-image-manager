import shutil

import pytest

from lim.core import luks, runner
from lim.core.errors import LimError
from lim.image import backup
from lim.storage import single_drive
from tests.e2e.storage import _blockdev

pytestmark = _blockdev.BOOT_STORAGE


@pytest.fixture
def before(monkeypatch):
    real_run = runner.run

    def add(word: str, happens) -> None:
        def run(cmd, **options):
            if word in cmd:
                happens()
                options["input_text"] = f"{_blockdev.THROWAWAY_LUKS_PHRASE}\n"
            return real_run(cmd, **options)

        monkeypatch.setattr(runner, "run", run)

    return add


def test_nobody_mounts_the_drive_while_restore_writes(drives, say, before, tmp_path):
    drive = drives(_blockdev.sparse(tmp_path / "drive.img", 320), partscan=True)
    _blockdev.partition(drive)
    _blockdev.run(["mkfs.btrfs", "-q", drive.partition_path], stdin_text=None)
    image = shutil.copy(tmp_path / "drive.img", tmp_path / "backup.img")
    folder = tmp_path / "mounted"
    folder.mkdir()
    refusals = []

    def mount() -> None:
        tried = _blockdev.attempt(["mount", drive.partition_path, str(folder)])
        _blockdev.attempt(["umount", str(folder)])
        refusals.append(tried.returncode)

    before("dd", mount)
    say(drive.device.name, str(image), drive.device.name)
    backup.run_restore()

    assert len(refusals) == 1
    assert refusals[0] != 0
    mount()
    assert refusals[1] == 0


def test_an_old_key_file_put_back_meanwhile_gets_no_second_slot(single, say, before):
    drive = single("drive")
    key = luks.LUKS_KEY_DIRECTORY / f"{_blockdev.lasting_name(drive.partition_path)}.keyfile"
    older = luks.new_secret()

    def put_back() -> None:
        key.write_text(older)

    before("luksAddKey", put_back)
    say(drive.device.name)
    with pytest.raises(LimError, match=r"does not open|Another program replaced"):
        single_drive.mount_on_boot()

    assert _blockdev.key_slots(drive.partition_path) == 1
    assert key.read_text() == older
    assert _blockdev.mappings(drive) == []
