import os
import shutil
import signal
from pathlib import Path

import pytest

from lim.core import device, runner, write_plan
from lim.core.device import Device
from lim.core.errors import LimError
from lim.storage import common, raid1, single_drive
from lim.storage.undo import Undo
from tests.unit.storage.conftest import (
    FIRST_UUID,
    NO_SUID,
    PHRASE,
    SECOND_UUID,
    SINGLE_UUID,
    btrfs_says,
)

RAID1_REPORT = f"""\
Label: none  uuid: fs-uuid
\tTotal devices 2 FS bytes used 144.00KiB
\tdevid    1 size 484.00MiB used 120.38MiB path /dev/mapper/encrypteddrive-{FIRST_UUID}
\tdevid    2 size 484.00MiB used 120.38MiB path /dev/mapper/encrypteddrive-{SECOND_UUID}
"""


SINGLE_ANSWERS = ("sdb", "sdb", "N", PHRASE, PHRASE)
RAID1_ANSWERS = ("sdb", "sdc", "sdb", "sdc", PHRASE, PHRASE)


def _volume_steps(fake_runner):
    steps = ("mount", "umount", "chown", "chmod", "mkdir")
    return [cmd for cmd in fake_runner.commands() if cmd[0] in steps]


def changing_commands(fake_runner):
    asks = ("lsblk", "findmnt")
    looks_for_luks = [cmd for cmd in fake_runner.commands() if cmd[:2] == ["cryptsetup", "isLuks"]]
    return [
        cmd for cmd in fake_runner.commands() if cmd[0] not in asks and cmd not in looks_for_luks
    ]


def _private_mount_sequence(staging, name, folder):
    volume = str(Path(staging) / "volume")
    return [
        ["mount", f"/dev/mapper/{name}", volume],
        ["chown", "owner:owner", volume],
        ["chmod", "0700", volume],
        ["umount", volume],
        ["mkdir", "-p", str(folder)],
        ["mount", *NO_SUID, f"/dev/mapper/{name}", str(folder)],
    ]


@pytest.mark.usefixtures("block_devices")
def test_single_drive_setup_command_sequence(fake_runner, answers, staging, media):
    answers(*SINGLE_ANSWERS)

    single_drive.setup()

    fdisk_calls = [
        (cmd, input_text)
        for kind, cmd, input_text in fake_runner.calls
        if kind == "run" and cmd[0] == "fdisk"
    ]
    assert [input_text for _, input_text in fdisk_calls] == [
        single_drive.CREATE_GPT_TABLE_INPUT,
        single_drive.CREATE_PARTITION_INPUT,
    ]
    name = f"encrypteddrive-{SINGLE_UUID}"
    assert len(fake_runner.find("cryptsetup", "luksFormat", "/dev/sdb1")) == 1
    assert len(fake_runner.find("cryptsetup", "luksOpen", "/dev/sdb1", name)) == 1
    assert len(fake_runner.find("mkfs.btrfs", f"/dev/mapper/{name}")) == 1
    assert _volume_steps(fake_runner) == _private_mount_sequence(staging, name, media / name)


@pytest.mark.usefixtures("block_devices", "staging")
@pytest.mark.parametrize("udevadm", ["/usr/bin/udevadm", None], ids=["with-udev", "without-udev"])
def test_every_fdisk_run_is_followed_by_a_wait_for_udev(fake_runner, answers, monkeypatch, udevadm):
    monkeypatch.setattr(shutil, "which", lambda _tool: udevadm)
    answers(*SINGLE_ANSWERS)
    single_drive.setup()
    waits = [["udevadm", "settle", "--timeout=30"]] * (udevadm is not None)
    commands = fake_runner.commands()
    after_fdisk = [index + 1 for index, cmd in enumerate(commands) if cmd[0] == "fdisk"]
    assert len(after_fdisk) == 2
    for index in after_fdisk:
        assert [cmd for cmd in commands[index : index + 1] if cmd[0] == "udevadm"] == waits
    assert "udevadm" not in fake_runner.required


def test_a_held_name_stays_open(tmp_path):
    disk = tmp_path / "sdb"
    disk.touch()
    device.hold_name(str(disk))
    assert disk in {descriptor.resolve() for descriptor in Path("/proc/self/fd").iterdir()}


@pytest.mark.usefixtures("block_devices")
def test_raid1_setup_restricts_the_root_before_the_public_mount(
    fake_runner, answers, staging, media
):
    btrfs_says(fake_runner, RAID1_REPORT)
    answers(*RAID1_ANSWERS)
    raid1.setup()
    assert _volume_steps(fake_runner) == _private_mount_sequence(
        staging,
        f"encrypteddrive-{FIRST_UUID}",
        media / "encrypteddrive-fs-uuid",
    )


@pytest.mark.usefixtures("block_devices")
def test_failed_restriction_unmounts_and_removes_the_staging_folder(fake_runner, answers, staging):
    fake_runner.failures.add("chmod")
    fake_runner.success_by_fragment["mountpoint"] = True
    answers(*SINGLE_ANSWERS)
    with pytest.raises(LimError, match="chmod"):
        single_drive.setup()
    assert _volume_steps(fake_runner)[-1] == ["umount", str(Path(staging) / "volume")]
    assert not Path(staging).exists()


@pytest.mark.usefixtures("block_devices")
def test_failed_mount_leaves_no_staging_folder(fake_runner, answers, staging):
    fake_runner.failures.add("mount /dev")
    answers(*SINGLE_ANSWERS)
    with pytest.raises(LimError, match="mount /dev"):
        single_drive.setup()
    assert not Path(staging).exists()


@pytest.mark.usefixtures("block_devices")
def test_a_stop_while_the_staging_folder_is_made_leaves_none(answers, staging, monkeypatch):
    mkdtemp = common.tempfile.mkdtemp

    def stopped(**options):
        made = mkdtemp(**options)
        os.kill(os.getpid(), signal.SIGINT)
        return made

    monkeypatch.setattr(common.tempfile, "mkdtemp", stopped)
    answers(*SINGLE_ANSWERS)
    with pytest.raises(KeyboardInterrupt):
        single_drive.setup()
    assert not Path(staging).exists()


@pytest.mark.usefixtures("block_devices", "staging")
@pytest.mark.parametrize("ends", ["its mount fails", "a stop comes first"])
def test_a_finished_volume_is_kept_and_closed_when(fake_runner, answers, capsys, monkeypatch, ends):
    fake_runner.success_by_fragment["isLuks /dev/sdb1"] = True
    run, keep = fake_runner.run, Undo.keep_the_result

    def opened(cmd, **options):
        if "luksOpen" in cmd:
            fake_runner.success_by_fragment[f"status encrypteddrive-{SINGLE_UUID}"] = True
        return run(cmd, **options)

    def stopped(undo: Undo) -> None:
        keep(undo)
        if ends == "a stop comes first":
            os.kill(os.getpid(), signal.SIGTERM)

    monkeypatch.setattr(runner, "run", opened)
    monkeypatch.setattr(Undo, "keep_the_result", stopped)
    fake_runner.failures.add("mkdir -p")
    answers(*SINGLE_ANSWERS)
    with pytest.raises((LimError, KeyboardInterrupt)):
        single_drive.setup()
    assert fake_runner.find("wipefs") == []
    assert fake_runner.find("luksClose", SINGLE_UUID)
    assert 'mount it with "lim --type mount"' in capsys.readouterr().out


@pytest.mark.usefixtures("block_devices", "staging")
def test_undo_does_not_wipe_a_disk_that_was_swapped_in(fake_runner, answers, capsys, monkeypatch):
    fake_runner.success_by_fragment["isLuks /dev/sdb1"] = True
    formatted = fake_runner.run

    def swap_while_cryptsetup_asks(cmd, **options):
        if "luksFormat" in cmd:
            fake_runner.swapped.add("/dev/sdb")
            raise KeyboardInterrupt
        return formatted(cmd, **options)

    monkeypatch.setattr(runner, "run", swap_while_cryptsetup_asks)
    answers(*SINGLE_ANSWERS)
    with pytest.raises(KeyboardInterrupt):
        single_drive.setup()
    assert fake_runner.find("wipefs") == []
    assert "no longer the disk" in capsys.readouterr().out


@pytest.mark.usefixtures("block_devices", "staging")
def test_raid1_setup_uses_both_whole_devices(fake_runner, answers):
    answers(*RAID1_ANSWERS)
    raid1.setup()
    assert len(fake_runner.find("cryptsetup", "luksFormat", "/dev/sdb")) == 1
    assert len(fake_runner.find("cryptsetup", "luksFormat", "/dev/sdc")) == 1
    mkfs = fake_runner.find("mkfs.btrfs", "-m raid1", "-d raid1")
    assert mkfs == [
        [
            "mkfs.btrfs",
            "-m",
            "raid1",
            "-d",
            "raid1",
            f"/dev/mapper/encrypteddrive-{FIRST_UUID}",
            f"/dev/mapper/encrypteddrive-{SECOND_UUID}",
        ]
    ]


ERASING = {
    "single": (single_drive.setup, ("sdb", "N", PHRASE, PHRASE), ["sdb"]),
    "raid1": (raid1.setup, ("sdb", "sdc", PHRASE, PHRASE), ["sdb", "sdc"]),
}
WRONG_NAME = {
    "single": (single_drive.setup, ("sdb", "sdc")),
    "raid1": (raid1.setup, ("sdb", "sdc", "sdb", "sdb")),
}


@pytest.mark.usefixtures("block_devices", "staging", "fake_runner")
@pytest.mark.parametrize("case", ERASING.values(), ids=ERASING.keys())
def test_erasing_storage_commands_plan_each_device(answers, planned, case):
    command, typed, names = case
    answers(*typed)
    command()
    assert planned == [(Device(name), write_plan.ERASES_DEVICE) for name in names]


@pytest.mark.usefixtures("block_devices")
@pytest.mark.parametrize("case", WRONG_NAME.values(), ids=WRONG_NAME.keys())
def test_a_wrong_typed_name_writes_nothing(fake_runner, answers, case):
    command, typed = case
    answers(*typed)
    with pytest.raises(LimError, match="typed name is not"):
        command()
    assert changing_commands(fake_runner) == []
