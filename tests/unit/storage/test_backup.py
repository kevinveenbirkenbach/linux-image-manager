import os
import signal
import stat
from pathlib import Path
from unittest import mock

import pytest

from lim.core import device as device_module
from lim.core.device import Device
from lim.core.errors import LimError
from lim.image import backup, chroot

SIZE = 4096


@pytest.fixture
def disk(monkeypatch, fake_runner):
    monkeypatch.setattr(device_module, "select_device", lambda: Device("sdz"))
    fake_runner.outputs["lsblk -bdno SIZE"] = str(SIZE)
    real_run = fake_runner.run

    def run(cmd, **options):
        done = real_run(cmd, **options)
        target = next((part[3:] for part in cmd if part.startswith("of=")), "")
        if cmd[0] == "dd" and target.startswith("/proc/"):
            Path(target).write_bytes(bytes(SIZE))
        return done

    monkeypatch.setattr(backup.runner, "run", run)
    return fake_runner


@pytest.mark.usefixtures("no_plan")
@pytest.mark.parametrize("typed", ["disk", "disk.img"])
def test_backup_image_is_root_only_and_gets_its_name_when_it_is_complete(
    disk, tmp_path, answers, typed
):
    answers(str(tmp_path / typed), "")

    backup.run_backup()

    copy = disk.find("dd", "if=/dev/sdz", f"of=/proc/{os.getpid()}/fd/", "conv=fsync")
    assert len(copy) == 1
    assert [path.name for path in tmp_path.iterdir()] == ["disk.img"]
    assert stat.S_IMODE((tmp_path / "disk.img").stat().st_mode) == 0o600


@pytest.mark.usefixtures("no_plan", "disk")
def test_a_cancel_after_the_last_step_says_that_the_backup_is_complete(
    tmp_path, answers, monkeypatch, capsys
):
    rename = Path.rename

    def cancelled(partial: Path, image: Path) -> None:
        rename(partial, image)
        raise KeyboardInterrupt

    monkeypatch.setattr(Path, "rename", cancelled)
    answers(str(tmp_path / "disk"), "")
    with pytest.raises(KeyboardInterrupt):
        backup.run_backup()
    assert [path.name for path in tmp_path.iterdir()] == ["disk.img"]
    said = capsys.readouterr().out
    assert f"Left behind: the complete backup {tmp_path / 'disk.img'}" in said


@pytest.mark.usefixtures("no_plan")
def test_a_backup_whose_folder_went_away_is_not_called_complete(disk, tmp_path, answers, capsys):
    folder = tmp_path / "stick"
    folder.mkdir()
    disk.failures.add("dd if")
    run = backup.runner.run

    def pulled(cmd, **options):
        (folder / "disk.img.part").unlink()
        folder.rmdir()
        return run(cmd, **options)

    answers(str(folder / "disk"), "")
    with mock.patch.object(backup.runner, "run", pulled), pytest.raises(LimError, match="dd"):
        backup.run_backup()
    assert f"Left behind: the unfinished {folder / 'disk.img.part'}" in capsys.readouterr().out


@pytest.mark.usefixtures("no_plan", "disk")
def test_a_stop_while_the_unfinished_image_is_made_leaves_none(tmp_path, answers, monkeypatch):
    make = os.open

    def stopped(path, *arguments):
        made = make(path, *arguments)
        if str(path).endswith(".part"):
            os.kill(os.getpid(), signal.SIGINT)
        return made

    monkeypatch.setattr(backup.os, "open", stopped)
    answers(str(tmp_path / "disk"), "")
    with pytest.raises(KeyboardInterrupt):
        backup.run_backup()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.usefixtures("no_plan")
def test_a_failed_backup_leaves_no_image(disk, tmp_path, answers):
    disk.failures.add("dd if")
    answers(str(tmp_path / "disk"), "")
    with pytest.raises(LimError, match='"dd" failed'):
        backup.run_backup()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.usefixtures("no_plan")
def test_a_short_copy_is_no_backup(disk, tmp_path, answers):
    disk.outputs["lsblk -bdno SIZE"] = str(SIZE + 1)
    answers(str(tmp_path / "disk"), "")
    with pytest.raises(LimError, match=f"Only {SIZE} of {SIZE + 1} bytes"):
        backup.run_backup()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.usefixtures("no_plan")
def test_a_disk_taken_into_use_during_the_copy_gives_no_backup(disk, tmp_path, answers):
    answers(str(tmp_path / "disk"), lambda: disk.busy.add("/dev/sdz") or "")
    with pytest.raises(LimError, match="is not free"):
        backup.run_backup()
    assert disk.find("dd") == []
    assert list(tmp_path.iterdir()) == []


@pytest.mark.usefixtures("no_plan", "disk")
def test_a_missing_folder_is_named(tmp_path, answers):
    answers(str(tmp_path / "nowhere/disk"))
    with pytest.raises(LimError, match="nowhere does not exist"):
        backup.run_backup()


@pytest.mark.usefixtures("no_plan")
def test_a_link_put_in_place_of_the_image_is_not_followed(disk, tmp_path, answers):
    victim = tmp_path / "victim"
    victim.write_text("untouched")
    folder = tmp_path / "images"
    folder.mkdir()

    def swap(_disk) -> None:
        partial = folder / "disk.img.part"
        if partial.exists() and not partial.is_symlink():
            partial.unlink()
            partial.symlink_to(victim)

    answers(str(folder / "disk"), "")
    with mock.patch.object(device_module, "refuse_changed", swap):
        backup.run_backup()
    assert disk.find("dd")
    assert victim.read_text() == "untouched"


@pytest.mark.usefixtures("planned", "disk")
def test_restore_names_what_a_smaller_image_leaves(tmp_path, answers, capsys):
    image = tmp_path / "disk.img"
    image.write_bytes(bytes(SIZE - 100))
    answers(str(image))
    backup.run_restore()
    assert "The last 100 bytes of /dev/sdz keep their old content" in capsys.readouterr().out


def test_restore_plans_the_disk_and_writes_no_new_file_into_dev(disk, tmp_path, answers, planned):
    image = tmp_path / "disk.img"
    image.write_bytes(bytes(SIZE))
    answers(str(image))

    backup.run_restore()

    assert planned == [(Device("sdz"), f"the device is overwritten with {image}")]
    assert disk.find("dd", f"if={image}", "of=/dev/sdz", "conv=nocreat,fsync")


def test_restore_refuses_a_disk_in_use(disk, tmp_path, answers):
    image = tmp_path / "disk.img"
    image.write_bytes(bytes(SIZE))
    disk.busy.add("/dev/sdz")
    answers(str(image))
    with pytest.raises(LimError, match="is not free"):
        backup.run_restore()
    assert disk.find("dd") == []


@pytest.mark.usefixtures("no_plan", "disk")
@pytest.mark.parametrize("size", [0, SIZE + 1])
def test_restore_refuses_an_image_that_does_not_fit(tmp_path, answers, size):
    image = tmp_path / "disk.img"
    image.write_bytes(bytes(size))
    answers(str(image))
    with pytest.raises(LimError, match=f"has {size} bytes"):
        backup.run_restore()


@pytest.mark.usefixtures("no_plan")
def test_chroot_opens_a_shell_without_a_plan(monkeypatch, fake_runner):
    monkeypatch.setattr(device_module, "select_device", lambda: Device("sdz"))
    monkeypatch.setattr(chroot, "ImageSession", mock.MagicMock())
    chroot.run_chroot()
    assert [cmd[0] for cmd in fake_runner.commands()] == ["chroot"]
