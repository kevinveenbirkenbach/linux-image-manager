import sys
from pathlib import Path

import pytest

from lim.core import device, runner, system
from lim.core.device import PluggedDisk
from lim.core.errors import LimError
from lim.image import setup
from lim.image.acquire import questions, transfer
from lim.image.plan import DiskAnswers, ImagePlan
from lim.image.session import ImageSession


@pytest.fixture
def plan(tmp_path):
    return ImagePlan(base_download_url="http://h/", image_name="pi.img.xz", image_folder=tmp_path)


@pytest.mark.parametrize("problem", [LimError("offline"), KeyboardInterrupt()])
def test_a_stopped_download_leaves_no_half_image_behind(plan, monkeypatch, problem):
    def stop_halfway(*_command, **_options):
        plan.image_path.write_bytes(b"half")
        raise problem

    monkeypatch.setattr(runner, "run", stop_halfway)
    with pytest.raises(type(problem)):
        transfer.download_image(plan, again=False)
    assert not plan.image_path.exists()


@pytest.mark.parametrize(("answer", "downloads"), [("", 0), ("y", 1)])
def test_an_image_on_this_machine_is_downloaded_again_only_after_a_yes(
    plan, fake_runner, answers, answer, downloads
):
    plan.image_path.touch()
    answers(answer)
    transfer.download_image(plan, again=questions.ask_download_again(plan))
    assert len(fake_runner.find("wget")) == downloads


@pytest.mark.parametrize("target", ["other", "missing"])
def test_a_download_never_writes_through_a_link(plan, monkeypatch, tmp_path, target):
    def download(command: list[str], **_options) -> None:
        Path(command[command.index("-O") + 1]).write_bytes(b"image")

    (tmp_path / "other").write_bytes(b"precious")
    plan.image_path.symlink_to(tmp_path / target)
    monkeypatch.setattr(runner, "run", download)
    transfer.download_image(plan, again=True)
    assert plan.image_path.read_bytes() == b"image"
    assert (tmp_path / "other").read_bytes() == b"precious"


@pytest.mark.usefixtures("fake_runner")
def test_a_machine_without_wget_keeps_the_image_it_has(plan, answers, monkeypatch):
    def refuse(*names: str) -> None:
        raise LimError(f"missing: {names}")

    plan.image_path.touch()
    monkeypatch.setattr(system, "require_tools", refuse)
    answers("y")
    with pytest.raises(LimError, match="wget"):
        questions.ask_download_again(plan)
    assert plan.image_path.exists()


@pytest.mark.usefixtures("answers")
def test_a_missing_image_is_downloaded_without_a_question(plan, fake_runner):
    transfer.download_image(plan, again=questions.ask_download_again(plan))
    assert len(fake_runner.find("wget")) == 1


@pytest.mark.parametrize("terminal", [True, False])
def test_a_download_into_a_log_shows_no_progress(plan, fake_runner, monkeypatch, terminal):
    monkeypatch.setattr(sys.stderr, "isatty", lambda: terminal)
    transfer.download_image(plan, again=False)
    assert ("-nv" in fake_runner.find("wget")[0]) is not terminal


@pytest.mark.parametrize(("wipe", "fails"), [(True, "wipefs"), (False, "conv=fsync")])
def test_an_image_that_was_not_written_names_the_erased_disk(plan, fake_runner, wipe, fails):
    session = ImageSession(PluggedDisk("sda", "plugged"))
    fake_runner.failures.add(fails)
    answers = DiskAnswers(written=True, passphrase=None, wipe=wipe, zeros=0)
    with pytest.raises(LimError):
        setup._write_image(plan, session, answers)
    assert device.unfinished() == {"/dev/sda": device.ERASED}


@pytest.mark.parametrize("wanted", [True, False])
def test_the_disk_is_wiped_and_zeroed_only_as_asked(plan, fake_runner, wanted):
    fake_runner.outputs["blockdev --getsize64 /dev/sda"] = str(1024 * 1024)
    answers = DiskAnswers(written=True, passphrase=None, wipe=wanted, zeros=8192 * wanted)
    setup._write_image(plan, ImageSession(PluggedDisk("sda", "plugged")), answers)
    assert bool(fake_runner.find("wipefs", "/dev/sda")) is wanted
    assert bool(fake_runner.find("of=/dev/sda", "if=/dev/zero", "count=8192")) is wanted


def test_a_stopped_copy_leaves_no_partition_of_the_image_mounted(
    plan, tmp_path, fake_runner, monkeypatch
):
    def stop(*_steps) -> None:
        raise KeyboardInterrupt

    session = ImageSession(PluggedDisk("sda", "plugged"))
    session.working_folder = tmp_path
    monkeypatch.setattr(transfer.loopimg, "attach", lambda _raw: "/dev/loop7")
    monkeypatch.setattr(transfer.loopimg, "partition", lambda loop, number: f"{loop}p{number}")
    monkeypatch.setattr(transfer, "_create_encrypted_layout", stop)
    monkeypatch.setattr(Path, "is_mount", lambda _path: True)
    with pytest.raises(KeyboardInterrupt):
        transfer.transfer_disk_image(plan, session)
    mounted = [cmd[-1] for cmd in fake_runner.find("mount -o ro")]
    assert [cmd[-1] for cmd in fake_runner.find("umount")] == mounted
    assert len(mounted) == len(fake_runner.find("rmdir")) == 2
    assert fake_runner.find("losetup", "/dev/loop7")
