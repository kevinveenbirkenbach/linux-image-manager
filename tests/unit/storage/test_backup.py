import contextlib
import errno
import os
import signal
import stat
import subprocess
from pathlib import Path
from unittest import mock

import pytest

from lim.core import device as device_module
from lim.core.device import Device
from lim.core.errors import LimError
from lim.image import backup

SIZE = 4096
OWN_DESCRIPTORS = Path("/proc/self/fd")


def _really(cmd: list[str]) -> bool:
    return subprocess.run(cmd, check=False, capture_output=True).returncode == 0


@pytest.fixture
def disk(monkeypatch, fake_runner):
    monkeypatch.setattr(device_module, "select_device", lambda: Device("sdz"))
    fake_runner.outputs["lsblk -bdno SIZE"] = str(SIZE)
    real_run = fake_runner.run

    def run(cmd, **options):
        done = real_run(cmd, **options)
        if cmd[0] == "mv":
            _really(cmd)
        target = next((part[3:] for part in cmd if part.startswith("of=")), "")
        if cmd[0] == "dd" and target.startswith("/proc/"):
            Path(target).write_bytes(bytes(SIZE))
        return done

    monkeypatch.setattr(backup.runner, "run", run)
    monkeypatch.setattr(backup.runner, "succeeds", _really)
    return fake_runner


@pytest.fixture(params=["hard links", "no hard links"])
def folder_with(request, monkeypatch, disk):
    if request.param == "no hard links":
        monkeypatch.setattr(backup.runner, "succeeds", disk.succeeds)


@pytest.mark.usefixtures("no_plan", "folder_with")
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
    def cancelled(cmd):
        assert _really(cmd)
        raise KeyboardInterrupt

    monkeypatch.setattr(backup.runner, "succeeds", cancelled)
    answers(str(tmp_path / "disk"), "")
    with pytest.raises(KeyboardInterrupt):
        backup.run_backup()
    assert [path.name for path in tmp_path.iterdir()] == ["disk.img"]
    said = capsys.readouterr().out
    assert f"Left behind: the complete backup {tmp_path / 'disk.img'}" in said


@pytest.mark.usefixtures("no_plan", "disk")
def test_a_stop_while_linux_writes_its_buffers_names_the_backup(
    tmp_path, answers, monkeypatch, capsys
):
    def stopped() -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(backup.runner, "sync_disks", stopped)
    answers(str(tmp_path / "disk"), "")
    with pytest.raises(KeyboardInterrupt):
        backup.run_backup()
    assert f"Left behind: the complete backup {tmp_path / 'disk.img'}" in capsys.readouterr().out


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
def test_a_backup_that_cannot_clean_up_after_itself_is_a_failure(
    tmp_path, answers, monkeypatch, capsys
):
    def read_only(_path: Path) -> None:
        raise OSError(errno.EPERM, "the folder takes no more changes")

    monkeypatch.setattr(Path, "unlink", read_only)
    answers(str(tmp_path / "disk"), "")
    with pytest.raises(LimError, match="takes no more changes"):
        backup.run_backup()
    assert "Left behind: the unfinished" in capsys.readouterr().out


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
def test_a_name_is_asked_until_there_is_one_and_may_start_in_the_home_of_the_user(home, answers):
    answers("", "~/card", "")
    backup.run_backup()
    assert [path.name for path in home.iterdir()] == ["card.img"]


@pytest.mark.usefixtures("no_plan", "disk")
def test_a_missing_folder_is_named(tmp_path, answers):
    answers(str(tmp_path / "nowhere/disk"))
    with pytest.raises(LimError, match="nowhere does not exist"):
        backup.run_backup()


@pytest.fixture
def swapped(monkeypatch, tmp_path):
    victim = tmp_path / "victim"
    victim.write_text("untouched")
    folder = tmp_path / "images"
    folder.mkdir()
    partial = folder / "disk.img.part"

    def swap(_disk) -> None:
        if partial.exists() and not partial.is_symlink():
            partial.unlink()
            partial.symlink_to(victim)

    monkeypatch.setattr(device_module, "refuse_changed", swap)
    yield folder
    assert partial.readlink() == victim
    assert victim.read_text() == "untouched"


@pytest.mark.usefixtures("no_plan", "folder_with")
@pytest.mark.parametrize(("fails", "said"), [("nothing", "did not become"), ("dd if", "failed")])
def test_a_link_put_in_place_of_the_image_does_not_become_the_backup(
    disk, swapped, answers, fails, said
):
    disk.failures.add(fails)
    answers(str(swapped / "disk"), "")
    with pytest.raises(LimError, match=said):
        backup.run_backup()
    assert [path.name for path in swapped.iterdir()] == ["disk.img.part"]


@pytest.mark.usefixtures("no_plan", "folder_with")
def test_an_image_made_during_the_copy_is_not_replaced(tmp_path, answers, monkeypatch):
    run = backup.runner.run

    def another_writer(cmd, **options):
        (tmp_path / "disk.img").write_text("of another program")
        return run(cmd, **options)

    monkeypatch.setattr(backup.runner, "run", another_writer)
    answers(str(tmp_path / "disk"), "")
    with pytest.raises(LimError, match="another program made that name"):
        backup.run_backup()
    assert [path.name for path in tmp_path.iterdir()] == ["disk.img"]
    assert (tmp_path / "disk.img").read_text() == "of another program"


@pytest.mark.usefixtures("no_plan")
@pytest.mark.parametrize("fails", ["dd if", "nothing"])
def test_no_descriptor_stays_open(disk, tmp_path, answers, fails):
    before = len(list(OWN_DESCRIPTORS.iterdir()))
    disk.failures.add(fails)
    answers(str(tmp_path / "disk"), "")
    with contextlib.suppress(LimError):
        backup.run_backup()
    assert len(list(OWN_DESCRIPTORS.iterdir())) == before
