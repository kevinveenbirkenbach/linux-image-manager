import pytest

from lim import cli
from lim.core import device, profiles, system, write_plan
from lim.image import crossarch

TARGET = "sdz"
SYSTEM_DISK = "nvme0n1"
pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture
def device_tree(fake_runner, monkeypatch):
    monkeypatch.setenv("SUDO_USER", system.real_user())
    monkeypatch.setattr(system, "ensure_root", lambda: None)
    monkeypatch.setattr(device, "is_block_device", lambda _path: True)
    monkeypatch.setattr(crossarch, "ensure_ready", lambda _architecture: None)
    fake_runner.outputs = {
        "-dno MODEL": "FAKE-USB-STICK",
        "-dno SIZE": "29.8G",
        "NAME,SIZE,FSTYPE,LABEL,MOUNTPOINT": f"{TARGET}1 512M vfat BOOT",
        f"NAME,TYPE /dev/{SYSTEM_DISK}": f"/dev/{SYSTEM_DISK} disk\n/dev/{SYSTEM_DISK}p2 part",
        f"NAME,TYPE /dev/{TARGET}": f"/dev/{TARGET} disk\n/dev/{TARGET}1 part",
    }

    def root_on(disk_partition: str) -> None:
        fake_runner.outputs["findmnt -nvo SOURCE"] = f"/dev/{disk_partition}"

    return root_on


def _guided(answers, *replies: str) -> None:
    answers("y", *replies)
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--type", "guided", "--profile", "pi4", "--auto-confirm"])
    assert exit_info.value.code == 1


def test_profiles_listing_names_every_profile(capsys):
    cli.main(["--type", "profiles"])
    listing = capsys.readouterr().out
    assert all(name in listing for name in profiles.names())


def test_guided_profile_refuses_the_running_system_disk(device_tree, answers, fake_runner, capsys):
    device_tree(f"{TARGET}1")
    _guided(answers, TARGET)
    output = capsys.readouterr().out
    assert "the disk holding the running system" in output
    assert write_plan.ERASES_DEVICE not in output
    assert not fake_runner.find("-dno MODEL")


def test_guided_profile_prints_the_plan_and_aborts_on_a_wrong_typed_name(
    device_tree, answers, fake_runner, capsys
):
    device_tree(f"{SYSTEM_DISK}p2")
    _guided(answers, TARGET, "sdy")
    output = capsys.readouterr().out
    assert f"/dev/{TARGET}: {write_plan.ERASES_DEVICE}" in output
    assert "FAKE-USB-STICK" in output
    assert "29.8G" in output
    assert f"{TARGET}1 512M vfat BOOT" in output
    assert f"typed name is not {TARGET}" in output
    assert "No disk was changed" in output
    assert not fake_runner.find("fdisk")
    assert not fake_runner.find("cryptsetup")
    assert not fake_runner.find("dd", "of=")
