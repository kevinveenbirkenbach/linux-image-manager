import os
import signal

import pytest

from lim.core import runner
from lim.core.errors import LimError
from lim.storage import raid1, single_drive
from lim.storage.undo import stop_waits, undone_on_failure
from tests.unit.storage.test_setup import RAID1_ANSWERS, SINGLE_ANSWERS

SET_UP = {
    "single": (single_drive.setup, SINGLE_ANSWERS),
    "raid1": (raid1.setup, RAID1_ANSWERS),
}

pytestmark = pytest.mark.usefixtures("block_devices", "staging")


@pytest.fixture(params=[signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
def stop_during(fake_runner, monkeypatch, request):
    run = fake_runner.run

    def arm(step: str) -> None:
        def stopped(cmd, **options):
            done = run(cmd, **options)
            if step in " ".join(cmd):
                os.kill(os.getpid(), request.param)
            return done

        monkeypatch.setattr(runner, "run", stopped)

    return arm


@pytest.fixture(params=SET_UP.values(), ids=SET_UP.keys())
def set_up(answers, request):
    command, typed = request.param
    answers(*typed)
    return command


@pytest.mark.parametrize("step", ["mkfs.btrfs", "mount /dev", "chown", "chmod"])
def test_a_stop_once_the_file_system_is_being_made_keeps_the_volume(
    fake_runner, set_up, capsys, stop_during, step
):
    stop_during(step)
    with pytest.raises(KeyboardInterrupt):
        set_up()
    assert fake_runner.find("chmod", "0700") != []
    assert fake_runner.find("wipefs") == fake_runner.find("mkdir") == []
    assert 'mount it with "lim --type mount"' in capsys.readouterr().out


def test_a_stop_before_the_file_system_is_made_is_undone(fake_runner, set_up, capsys, stop_during):
    stop_during("luksOpen")
    with pytest.raises(KeyboardInterrupt):
        set_up()
    assert fake_runner.find("mkfs.btrfs") == fake_runner.find("chmod") == []
    assert "Everything this run changed is undone." in capsys.readouterr().out


def test_a_new_disk_the_desktop_opened_first_is_used_under_its_name(fake_runner, answers):
    fake_runner.outputs["-nrpo NAME,TYPE /dev/sdb1"] = "/dev/sdb1 part\n/dev/mapper/desktop crypt"
    answers(*SINGLE_ANSWERS)
    single_drive.setup()
    assert fake_runner.find("mkfs.btrfs", "/dev/mapper/desktop") != []
    mounted = [part for cmd in fake_runner.find("mount") for part in cmd if "/mapper/" in part]
    assert set(mounted) == {"/dev/mapper/desktop"}


def test_a_failure_counts_more_than_a_stop_that_waited():
    def fail_after_a_stop() -> None:
        with stop_waits():
            os.kill(os.getpid(), signal.SIGTERM)
            raise LimError("chown failed")

    with undone_on_failure(), pytest.raises(LimError, match="chown failed"):
        fail_after_a_stop()
