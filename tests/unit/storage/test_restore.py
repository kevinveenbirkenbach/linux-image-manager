import os
from functools import partial
from pathlib import Path

import pytest

from lim.core import device as device_module
from lim.core import system, write_plan
from lim.core.device import Device
from lim.core.errors import LimError
from lim.image import backup

SIZE = 4096
OLD_PARTITIONS = "may still use the old partitions of /dev/sdz"


@pytest.fixture
def image(monkeypatch, fake_runner, tmp_path, answers):
    monkeypatch.setattr(device_module, "select_device", lambda: Device("sdz"))
    fake_runner.outputs["lsblk -bdno SIZE"] = str(SIZE)
    path = tmp_path / "disk.img"
    path.write_bytes(bytes(SIZE))
    answers(str(path))
    return path


@pytest.mark.usefixtures("planned")
def test_restore_names_what_a_smaller_image_leaves(image, capsys):
    image.write_bytes(bytes(SIZE - 100))
    backup.run_restore()
    assert "The last 100 bytes of /dev/sdz keep their old content" in capsys.readouterr().out


def test_restore_plans_the_disk_and_writes_no_new_file_into_dev(fake_runner, image, planned):
    backup.run_restore()

    assert planned == [(Device("sdz"), f"the device is overwritten with {image}")]
    opened = f"if=/proc/{os.getpid()}/fd/"
    assert fake_runner.find("dd", opened, "of=/dev/sdz", "conv=nocreat,fsync")


@pytest.mark.usefixtures("planned", "image")
def test_restore_holds_the_disk_only_while_it_writes(fake_runner):
    backup.run_restore()

    steps = [cmd[0] for cmd in fake_runner.commands()]
    assert steps.index("hold") < steps.index("dd") < steps.index("release")
    assert steps.index("release") < steps.index("blockdev")


def test_a_disk_taken_at_the_last_moment_is_not_free(monkeypatch):
    monkeypatch.setattr(write_plan, "refuse_changed", lambda _disk: None)
    missing = device_module.PluggedDisk("no-such-disk", "plugged")
    with (
        pytest.raises(LimError, match="/dev/no-such-disk is not free"),
        write_plan.reserved(missing),
    ):
        pytest.fail("held")


@pytest.mark.usefixtures("image")
def test_restore_refuses_a_disk_in_use(fake_runner):
    fake_runner.busy.add("/dev/sdz")
    with pytest.raises(LimError, match="is not free"):
        backup.run_restore()
    assert fake_runner.find("dd") == []


@pytest.mark.usefixtures("no_plan")
@pytest.mark.parametrize("size", [0, SIZE + 1])
def test_restore_refuses_an_image_that_does_not_fit(image, size):
    image.write_bytes(bytes(size))
    with pytest.raises(LimError, match=f"has {size} bytes"):
        backup.run_restore()


def test_an_image_changed_while_lim_asks_is_not_written(fake_runner, image, monkeypatch):
    def confirm(target, _effect):
        os.truncate(image, SIZE - 1)
        return device_module.PluggedDisk(target.name, "plugged")

    monkeypatch.setattr(backup.write_plan, "confirm_plan", confirm)
    with pytest.raises(LimError, match="was changed after lim had looked at it"):
        backup.run_restore()
    assert fake_runner.find("dd") == []
    assert device_module.unfinished() == {}


@pytest.mark.usefixtures("planned")
def test_an_image_that_shrinks_during_the_copy_is_no_success(image, monkeypatch, capsys):
    run = backup.runner.run

    def shrink(cmd, **options):
        os.truncate(image, SIZE - 1)
        return run(cmd, **options)

    monkeypatch.setattr(backup.runner, "run", shrink)
    with pytest.raises(LimError, match="was changed after lim had looked at it"):
        backup.run_restore()
    assert "/dev/sdz, which may hold only a part of the backup" in capsys.readouterr().out
    assert device_module.unfinished() == {"/dev/sdz": backup.PARTLY_RESTORED}


@pytest.mark.usefixtures("planned")
def test_an_image_put_in_place_of_the_checked_one_is_not_read(image, monkeypatch):
    read = []

    def copy(cmd, **_options):
        source = next(part[3:] for part in cmd if part.startswith("if="))
        other = image.with_name("other")
        other.write_bytes(b"x" * SIZE)
        other.rename(image)
        read.append(Path(source).read_bytes())

    monkeypatch.setattr(backup.runner, "run", copy)
    backup.run_restore()
    assert read == [bytes(SIZE)]


@pytest.mark.usefixtures("planned", "image")
@pytest.mark.parametrize("read_again", [True, False])
def test_restore_says_when_linux_keeps_the_old_partitions(fake_runner, capsys, read_again):
    fake_runner.success_by_fragment["blockdev --rereadpt /dev/sdz"] = read_again
    backup.run_restore()
    assert (OLD_PARTITIONS in capsys.readouterr().out) != read_again


@pytest.mark.usefixtures("planned", "image", "fake_runner")
def test_a_stop_after_the_copy_calls_the_backup_complete(monkeypatch, capsys):
    def stopped() -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(backup.runner, "sync_disks", stopped)
    with pytest.raises(KeyboardInterrupt):
        backup.run_restore()
    assert device_module.unfinished() == {"/dev/sdz": backup.RESTORED}
    assert "Left behind: the complete backup" in capsys.readouterr().out


def _rewrite_in_place(image: Path) -> None:
    status = image.stat()
    image.write_bytes(b"x" * SIZE)
    os.utime(image, ns=(status.st_atime_ns, status.st_mtime_ns + 1))


def _stop(number: int, _image: Path) -> None:
    os.kill(os.getpid(), number)


def _fail_to_copy(_image: Path) -> None:
    raise LimError('"dd" failed.')


INTERRUPTIONS = {
    **{number.name: partial(_stop, number) for number in system.STOP_SIGNALS},
    "a failure": _fail_to_copy,
    "a shorter image": lambda image: os.truncate(image, SIZE - 1),
    "an image rewritten": _rewrite_in_place,
}


@pytest.mark.usefixtures("planned", "quiet_signals")
@pytest.mark.parametrize("happens", INTERRUPTIONS.values(), ids=INTERRUPTIONS.keys())
def test_a_restore_cut_short_names_the_part_and_the_command_to_run_again(
    image, monkeypatch, capsys, happens
):
    run = backup.runner.run

    def while_it_writes(cmd, **options):
        happens(image)
        return run(cmd, **options)

    monkeypatch.setattr(backup.runner, "run", while_it_writes)
    with pytest.raises((LimError, KeyboardInterrupt)):
        backup.run_restore()
    said = capsys.readouterr().out
    assert "/dev/sdz, which may hold only a part of the backup" in said
    assert 'run "lim --type restore" again' in said
    assert device_module.unfinished() == {"/dev/sdz": backup.PARTLY_RESTORED}


@pytest.mark.usefixtures("image")
def test_restore_writes_no_disk_that_was_swapped_while_its_name_was_typed(fake_runner, answers):
    def swap_and_type() -> str:
        fake_runner.swapped.add("/dev/sdz")
        return "sdz"

    answers(swap_and_type)
    with pytest.raises(LimError, match="/dev/sdz is no longer the disk you confirmed"):
        backup.run_restore()
    assert fake_runner.find("dd") == []
