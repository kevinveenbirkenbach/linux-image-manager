import contextlib

import pytest

from lim.core import device, luks, system
from lim.core.errors import LimError
from lim.image import chroot, wizard
from lim.storage import encrypt, raid1, single_drive
from tests.unit.storage.conftest import FIRST_UUID, PHRASE, SECOND_UUID
from tests.unit.storage.test_setup import (
    RAID1_ANSWERS,
    SINGLE_ANSWERS,
    changing_commands,
)

REQUIRE_TOOLS = system.require_tools
STORAGE = {
    "single": single_drive.setup,
    "raid1": raid1.setup,
    "mount": single_drive.mount,
    "umount": single_drive.umount,
    "single-boot": single_drive.mount_on_boot,
    "raid1-boot": raid1.mount_on_boot,
}
NEW_VOLUME = {
    "single": (single_drive.setup, SINGLE_ANSWERS, 2),
    "raid1": (raid1.setup, RAID1_ANSWERS, 4),
}

CHANGES = {"swapped": "is no longer the disk you confirmed", "busy": "is not free"}
CHANGED_WHILE_LIM_ASKS = {
    "for its name": (single_drive.setup, ("sdb",), "sdb", ()),
    "for the overwrite": (single_drive.setup, ("sdb", "sdb"), "y", (PHRASE, PHRASE)),
    "for no overwrite": (single_drive.setup, ("sdb", "sdb"), "n", (PHRASE, PHRASE)),
    "for the passphrase": (single_drive.setup, ("sdb", "sdb", "n", PHRASE), PHRASE, ()),
    "for the second disk": (raid1.setup, ("sdb", "sdc", "sdb"), "sdc", (PHRASE, PHRASE)),
}


@pytest.mark.usefixtures("block_devices")
@pytest.mark.parametrize("change", CHANGES)
@pytest.mark.parametrize("case", CHANGED_WHILE_LIM_ASKS.values(), ids=CHANGED_WHILE_LIM_ASKS.keys())
def test_a_disk_changed_after_its_plan_is_not_written(fake_runner, answers, case, change):
    command, typed, reply, rest = case

    def change_the_disk() -> str:
        getattr(fake_runner, change).add("/dev/sdb")
        return reply

    answers(*typed, change_the_disk, *rest)
    with pytest.raises(LimError, match=f"/dev/sdb {CHANGES[change]}"):
        command()
    assert changing_commands(fake_runner) == []


@pytest.mark.usefixtures("block_devices")
@pytest.mark.parametrize("change", CHANGES)
def test_a_changed_second_disk_leaves_the_first_one_as_it_was(fake_runner, answers, change):
    def change_the_second() -> str:
        getattr(fake_runner, change).add("/dev/sdc")
        return PHRASE

    answers(*RAID1_ANSWERS[:-1], change_the_second)
    with pytest.raises(LimError, match=f"/dev/sdc {CHANGES[change]}"):
        raid1.setup()
    assert changing_commands(fake_runner) == []


@pytest.mark.usefixtures("block_devices", "staging")
@pytest.mark.parametrize("case", NEW_VOLUME.values(), ids=NEW_VOLUME.keys())
def test_the_new_passphrase_reaches_cryptsetup_only_on_its_input(
    fake_runner, answers, capsys, case
):
    command, typed, uses = case
    answers(*typed)
    command()
    assert answers.ended == ["last_question"]
    handed = [text for _, cmd, text in fake_runner.calls if {"luksFormat", "luksOpen"} & {*cmd}]
    assert handed == [f"{PHRASE}\n"] * uses
    assert not any(PHRASE in " ".join(cmd) for cmd in fake_runner.commands())
    assert PHRASE not in "".join(capsys.readouterr())


@pytest.mark.usefixtures("fake_runner", "answers")
@pytest.mark.parametrize("command", STORAGE.values(), ids=STORAGE.keys())
def test_a_missing_tool_is_named_before_the_first_question(monkeypatch, command):
    monkeypatch.setattr(system, "require_tools", REQUIRE_TOOLS)
    monkeypatch.setattr(system.shutil, "which", lambda _name: None)
    with pytest.raises(LimError, match="cryptsetup"):
        command()


@pytest.mark.usefixtures("block_devices")
def test_umount_closes_a_raid1_made_of_partitions(fake_runner, answers, mounted_volume):
    names = [f"encrypteddrive-{uuid}" for uuid in (FIRST_UUID, SECOND_UUID)]
    paths = [f"/dev/mapper/{name}" for name in names]
    for partition, uuid in (("/dev/sdb3", FIRST_UUID), ("/dev/sdc3", SECOND_UUID)):
        fake_runner.success_by_fragment[f"isLuks {partition}"] = True
        fake_runner.outputs[f"luksDump {partition}"] = f"UUID: {uuid}"
    fake_runner.outputs["NAME,TYPE /dev/sdb3"] = f"/dev/sdb3 part\n{paths[0]} crypt"
    fake_runner.success_by_fragment["cryptsetup status"] = True
    fake_runner.outputs["findmnt -vlJo"] = (
        f'{{"filesystems": [{{"source": "{paths[0]}", "target": "/srv", "fstype": "btrfs"}}]}}'
    )
    mounted_volume(*paths, total=2)
    answers("sdb3")
    single_drive.umount()
    assert fake_runner.find("umount") == [["umount", "/srv"]]
    assert {cmd[-1] for cmd in fake_runner.find("luksClose")} == {*names}


@pytest.mark.usefixtures("block_devices")
def test_a_passphrase_nobody_typed_gets_no_advice_about_the_keyboard(fake_runner, answers):
    fake_runner.failures.add("luksOpen")
    answers("sdb", "sdb", "n", "one", "one")
    with pytest.raises(LimError, match="was not unlocked") as failed:
        single_drive.setup()
    assert luks.NO_KEY_FOUND not in str(failed.value)


def _stop(*_ignored) -> str:
    raise KeyboardInterrupt


WHOLE_DISK = {
    "guided": wizard._select_target,
    "image": device.select_unmounted_device,
    "single": single_drive.setup,
    "chroot": chroot.run_chroot,
}


@pytest.mark.parametrize("command", WHOLE_DISK.values(), ids=WHOLE_DISK.keys())
def test_a_partition_is_no_whole_disk(fake_runner, answers, tmp_path, monkeypatch, command):
    (tmp_path / "sdb1").mkdir()
    (tmp_path / "sdb1/partition").write_text("1\n")
    monkeypatch.setattr(device, "SYS_CLASS_BLOCK_PATH", tmp_path)
    monkeypatch.setattr(device, "is_block_device", lambda _path: True)
    monkeypatch.setattr(chroot, "ImageSession", _stop)
    answers("sdb1", "sdb", _stop)
    with contextlib.suppress(KeyboardInterrupt):
        command()
    assert [cmd[-1] for cmd in fake_runner.find("NAME,TYPE")][:2] == ["/dev/sdb1", "/dev/sdb"]


@pytest.mark.usefixtures("block_devices")
def test_a_wrong_passphrase_is_explained(fake_runner, answers):
    fake_runner.success_by_fragment["isLuks /dev/sdb1"] = True
    fake_runner.failures.add("luksOpen")
    answers("sdb")
    with pytest.raises(LimError, match="passphrase"):
        single_drive.mount()
    assert fake_runner.find("mount") == []


NEEDED = {
    "single": {"cryptsetup", "fdisk", "mkfs.btrfs"},
    "raid1": {"btrfs", "cryptsetup", "mkfs.btrfs"},
    "mount": {"cryptsetup"},
    "umount": {"cryptsetup"},
    "single-boot": {"cryptsetup"},
    "raid1-boot": {"btrfs", "cryptsetup"},
}


@pytest.mark.parametrize("name", NEEDED)
def test_each_command_checks_every_tool_it_uses(fake_runner, answers, name):
    answers(_stop)
    with pytest.raises(KeyboardInterrupt):
        STORAGE[name]()
    assert set(fake_runner.required) == NEEDED[name]


@pytest.mark.usefixtures("block_devices")
@pytest.mark.parametrize(("kind", "needed"), [("btrfs", True), ("ext4", False)])
def test_only_a_btrfs_disk_needs_the_btrfs_tool(fake_runner, answers, kind, needed):
    fake_runner.success_by_fragment["isLuks /dev/sdb1"] = True
    fake_runner.outputs["blkid -p -s TYPE"] = kind
    answers("sdb")
    with contextlib.suppress(LimError):
        single_drive.mount()
    assert ("btrfs" in fake_runner.required) is needed
    assert bool(fake_runner.find("btrfs filesystem show")) is needed


@pytest.mark.usefixtures("block_devices")
def test_a_disk_swapped_while_the_first_one_is_encrypted_is_not_written(
    fake_runner, answers, monkeypatch
):
    encrypt_first = encrypt.encrypt

    def swap_the_second(*arguments) -> None:
        encrypt_first(*arguments)
        fake_runner.swapped.add("/dev/sdc")

    monkeypatch.setattr(encrypt, "encrypt", swap_the_second)
    answers(*RAID1_ANSWERS)
    with pytest.raises(LimError, match="/dev/sdc is no longer the disk"):
        raid1.setup()
    assert fake_runner.find("luksFormat", "/dev/sdb")
    assert fake_runner.find("luksFormat", "/dev/sdc") == []


@pytest.mark.usefixtures("block_devices")
@pytest.mark.parametrize("zeros", ["y", "n"])
def test_a_disk_full_of_zeros_is_never_called_undone(fake_runner, answers, capsys, zeros):
    fake_runner.outputs["blockdev --getsize64 /dev/sdb"] = str(1024 * 1024)
    fake_runner.failures.add("fdisk")
    answers("sdb", "sdb", zeros, PHRASE, PHRASE)
    with pytest.raises(LimError):
        single_drive.setup()
    said = capsys.readouterr().out
    assert (encrypt.HALF_DONE in said) is (zeros == "y")
    assert ("is undone" in said) is (zeros == "n")
