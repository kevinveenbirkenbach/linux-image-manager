from pathlib import Path

import pytest

from lim import cli
from lim.core import device, system, write_plan
from lim.image import crossarch

DISK = "sdz"
ERASING = ("guided", "image", "single", "raid1")
CHOOSING = (
    *ERASING,
    "boot-update",
    "backup",
    "restore",
    "chroot",
    "mount",
    "umount",
    "single-boot",
    "raid1-boot",
)
READING = {"lsblk", "findmnt"}
FIELDS = {
    "model": ("-dno MODEL", "FAKE-USB-STICK"),
    "size": ("-dno SIZE", "29.8G"),
    "partitions": ("NAME,SIZE,FSTYPE,LABEL,MOUNTPOINT", f"{DISK}1 512M vfat BOOT"),
}
pytestmark = pytest.mark.usefixtures("home", "lock_path")


@pytest.fixture
def machine(fake_runner, monkeypatch, tmp_path):
    by_id = tmp_path / "by-id"
    by_id.mkdir()
    (by_id / "usb-Stick_1").symlink_to(f"/dev/{DISK}")
    monkeypatch.setattr(write_plan, "BY_ID_DIRECTORY", by_id)
    monkeypatch.setattr(system, "is_root", lambda: True)
    monkeypatch.setenv("SUDO_USER", "op")
    monkeypatch.setattr(device, "is_block_device", lambda _path: True)
    monkeypatch.setattr(crossarch, "ensure_ready", lambda _architecture: None)
    fake_runner.outputs = dict(FIELDS.values())
    return by_id / "usb-Stick_1"


def _stopped(answers, command: str, *replies: str) -> None:
    before, options = (["y"], ["--profile", "pi4"]) if command == "guided" else ([], [])
    answers(*before, *replies)
    with pytest.raises(SystemExit) as stopped:
        cli.main(["--type", command, "--auto-confirm", *options])
    assert stopped.value.code == 1


@pytest.mark.parametrize("command", CHOOSING)
def test_the_disk_of_the_running_system_is_refused_by_its_link_too(
    machine: Path, answers, fake_runner, capsys, command
):
    fake_runner.outputs = {
        "findmnt -nvo SOURCE": f"/dev/{DISK}1",
        "NAME,TYPE": f"/dev/{DISK}1 part\n/dev/{DISK} disk",
    }
    _stopped(answers, command, str(machine))
    said = "".join(capsys.readouterr())
    assert f"/dev/{DISK} cannot be used" in said
    assert "Plan for" not in said
    assert {used[0] for used in fake_runner.commands()} <= READING


@pytest.mark.parametrize("command", ERASING)
def test_the_plan_shows_what_is_erased_before_the_name_is_typed(
    machine: Path, answers, fake_runner, capsys, command
):
    disks = [DISK, "sdy"] if command == "raid1" else [DISK]
    _stopped(answers, command, *disks, "sdx")
    said = "".join(capsys.readouterr())
    shown = [str(machine), *(text for _, text in FIELDS.values()), write_plan.ERASES_DEVICE]
    assert [text for text in shown if text not in said] == []
    assert not fake_runner.held
