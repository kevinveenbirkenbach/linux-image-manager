import os
import shutil

import pytest

from lim.core import runner
from lim.core.errors import LimError
from lim.image import backup
from tests.e2e.storage import _blockdev

pytestmark = _blockdev.ROOT_STORAGE

SOURCE_MIB = 8
FOLDER_MIB = 64


@pytest.fixture
def source(drives, tmp_path):
    backing = tmp_path / "source.img"
    backing.write_bytes(os.urandom(SOURCE_MIB * _blockdev.MIB))
    return drives(backing, partscan=False), backing.read_bytes()


@pytest.fixture(params=[True, False], ids=["hard links", "no hard links"])
def folder(request, tmp_path):
    images = tmp_path / "images"
    images.mkdir()
    if request.param:
        yield images, True
        return
    if shutil.which("mkfs.vfat") is None:
        pytest.skip("needs mkfs.vfat")
    backing = _blockdev.sparse(tmp_path / "vfat.img", FOLDER_MIB)
    _blockdev.run(["mkfs.vfat", str(backing)], stdin_text=None)
    _blockdev.run(["mount", "-o", "loop", str(backing), str(images)], stdin_text=None)
    yield images, False
    _blockdev.run(["umount", str(images)], stdin_text=None)


def _back_up(say, drive: _blockdev.Drive, image) -> None:
    say(drive.device.name, str(image), "")
    backup.run_backup()


def test_a_backup_stopped_at_any_step_leaves_no_image_and_no_part(source, folder, stopper, say):
    drive, content = source
    images, links = folder
    image, part = images / "disk.img", images / "disk.img.part"

    named_by = "ln" if links else "mv"

    def check(step: str) -> None:
        done = stopper.seen[:-1] if stopper.fails else stopper.seen
        assert not part.exists(), step
        assert image.exists() == any(ran.split()[0] == named_by for ran in done), step
        assert not image.exists() or image.read_bytes() == content, step
        image.unlink(missing_ok=True)

    steps = stopper.every_stop(lambda: _back_up(say, drive, image), check)

    assert [step.split()[0] for step in steps if step.split()[0] in ("dd", named_by, "sync")] == [
        "dd",
        named_by,
        "sync",
    ]
    assert image.read_bytes() == content


@pytest.mark.parametrize("name", ["disk.img", "disk.img.part"])
def test_a_file_another_program_puts_there_meanwhile_stays(source, folder, say, monkeypatch, name):
    drive, _ = source
    images, _ = folder
    other = os.urandom(_blockdev.MIB)
    run = runner.run

    def while_it_copies(cmd, **options):
        if cmd[0] == "dd":
            (images / name).unlink(missing_ok=True)
            (images / name).write_bytes(other)
        return run(cmd, **options)

    monkeypatch.setattr(runner, "run", while_it_copies)
    with pytest.raises(LimError):
        _back_up(say, drive, images / "disk")

    assert [path.name for path in images.iterdir()] == [name]
    assert (images / name).read_bytes() == other
