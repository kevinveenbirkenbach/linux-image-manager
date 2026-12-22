from pathlib import Path

import pytest

from lim.core import device, write_plan
from lim.core.device import Device
from lim.core.errors import LimError
from lim.storage import common, raid1, single_drive
from lim.storage.common import StorageTarget


@pytest.fixture
def block_devices(monkeypatch):
    monkeypatch.setattr(device, "is_block_device", lambda path: True)
    monkeypatch.setattr(Device, "optimal_blocksize", property(lambda self: "4K"))


@pytest.fixture
def staging(monkeypatch, tmp_path):
    folder = tmp_path / "lim-mount-x"

    def mkdtemp(**_options):
        folder.mkdir(mode=0o700)
        return str(folder)

    monkeypatch.setattr(common.tempfile, "mkdtemp", mkdtemp)
    return str(folder)


def _volume_steps(fake_runner):
    steps = ("mount", "umount", "chown", "chmod", "mkdir")
    return [cmd for cmd in fake_runner.commands() if cmd[0] in steps]


def _private_mount_sequence(staging, name):
    volume = str(Path(staging) / "volume")
    return [
        ["mount", f"/dev/mapper/{name}", volume],
        ["chown", "kevin:kevin", volume],
        ["chmod", "0700", volume],
        ["umount", volume],
        ["mkdir", "-p", f"/media/{name}"],
        ["mount", f"/dev/mapper/{name}", f"/media/{name}"],
    ]


def test_storage_target_derives_all_paths():
    target = StorageTarget(Device("sdb"))
    assert target.mapper_name == "encrypteddrive-sdb"
    assert target.mapper_path == "/dev/mapper/encrypteddrive-sdb"
    assert target.mount_path == "/media/encrypteddrive-sdb"
    assert target.partition_path == "/dev/sdb1"


@pytest.mark.usefixtures("block_devices")
def test_single_drive_setup_command_sequence(fake_runner, answers, staging, monkeypatch):
    monkeypatch.setattr("lim.core.system.real_user", lambda: "kevin")
    answers("sdb", "sdb", "N")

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
    assert len(fake_runner.find("cryptsetup", "-y", "luksFormat", "/dev/sdb1")) == 1
    assert len(fake_runner.find("cryptsetup", "luksOpen", "encrypteddrive-sdb")) == 1
    assert len(fake_runner.find("mkfs.btrfs", "/dev/mapper/encrypteddrive-sdb")) == 1
    assert _volume_steps(fake_runner) == _private_mount_sequence(staging, "encrypteddrive-sdb")


def test_single_drive_umount(fake_runner, answers, block_devices):
    answers("sdb")
    single_drive.umount()
    assert len(fake_runner.find("umount", "/dev/mapper/encrypteddrive-sdb")) == 1
    assert len(fake_runner.find("cryptsetup", "luksClose", "encrypteddrive-sdb")) == 1


@pytest.mark.usefixtures("block_devices")
def test_raid1_setup_restricts_the_root_before_the_public_mount(
    fake_runner, answers, staging, monkeypatch
):
    monkeypatch.setattr("lim.core.system.real_user", lambda: "kevin")
    answers("sdb", "sdc", "sdb", "sdc")
    raid1.setup()
    assert _volume_steps(fake_runner) == _private_mount_sequence(staging, "encrypteddrive-sdb")


@pytest.mark.usefixtures("block_devices")
def test_failed_restriction_unmounts_and_removes_the_staging_folder(
    fake_runner, staging, monkeypatch
):
    monkeypatch.setattr("lim.core.system.real_user", lambda: "kevin")
    fake_runner.failures.add("chmod")
    with pytest.raises(LimError):
        common.mount_private(StorageTarget(Device("sdb")))
    assert fake_runner.commands()[-1] == ["umount", str(Path(staging) / "volume")]
    assert not Path(staging).exists()


def test_failed_mount_leaves_no_staging_folder(fake_runner, staging, monkeypatch):
    monkeypatch.setattr("lim.core.system.real_user", lambda: "kevin")
    fake_runner.failures.add("mount")
    with pytest.raises(LimError):
        common.mount_private(StorageTarget(Device("sdb")))
    assert not Path(staging).exists()


@pytest.mark.usefixtures("block_devices", "staging")
def test_raid1_setup_uses_both_whole_devices(fake_runner, answers, monkeypatch):
    monkeypatch.setattr("lim.core.system.real_user", lambda: "kevin")
    answers("sdb", "sdc", "sdb", "sdc")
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
            "/dev/mapper/encrypteddrive-sdb",
            "/dev/mapper/encrypteddrive-sdc",
        ]
    ]


ERASING = {
    "single": (single_drive.setup, ("sdb", "N"), ["sdb"]),
    "raid1": (raid1.setup, ("sdb", "sdc"), ["sdb", "sdc"]),
}
WRONG_NAME = {
    "single": (single_drive.setup, ("sdb", "sdc")),
    "raid1": (raid1.setup, ("sdb", "sdc", "sdb", "sdb")),
}


@pytest.mark.usefixtures("block_devices", "staging", "fake_runner")
@pytest.mark.parametrize("case", ERASING.values(), ids=ERASING.keys())
def test_erasing_storage_commands_plan_each_device(answers, planned, monkeypatch, case):
    command, typed, names = case
    monkeypatch.setattr("lim.core.system.real_user", lambda: "kevin")
    answers(*typed)
    command()
    assert planned == [(Device(name), write_plan.ERASES_DEVICE) for name in names]


@pytest.mark.usefixtures("block_devices")
@pytest.mark.parametrize("case", WRONG_NAME.values(), ids=WRONG_NAME.keys())
def test_a_wrong_typed_name_writes_nothing(fake_runner, answers, case):
    command, typed = case
    answers(*typed)
    with pytest.raises(LimError, match="did not match"):
        command()
    assert {cmd[0] for cmd in fake_runner.commands()} <= {"lsblk", "findmnt"}
