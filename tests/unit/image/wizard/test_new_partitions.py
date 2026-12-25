import pytest

from lim.core.device import PluggedDisk
from lim.image.acquire import transfer
from lim.image.plan import ImagePlan
from lim.image.session import ImageSession
from lim.storage import common


@pytest.mark.parametrize(
    ("udevadm", "steps"),
    [
        ("/usr/bin/udevadm", ["fdisk", "udevadm settle --timeout=30", "mkfs.vfat"]),
        (None, ["fdisk", "mkfs.vfat"]),
    ],
    ids=["with-udev", "without-udev"],
)
def test_nothing_is_written_to_a_new_partition_before_udev_is_done(
    fake_runner, monkeypatch, udevadm, steps
):
    monkeypatch.setattr(common.shutil, "which", lambda _tool: udevadm)
    session = ImageSession(PluggedDisk("sda", "plugged"))
    transfer._create_partitions(ImagePlan(distribution="arch"), session)
    lines = [" ".join(cmd) for cmd in fake_runner.commands()]
    assert [step for line in lines for step in steps if line.startswith(step)] == steps
    assert len([line for line in lines if line.startswith("udevadm")]) == len(steps) - 2


def test_a_wait_for_udev_that_runs_out_does_not_stop_lim(monkeypatch, fake_runner):
    monkeypatch.setattr(common.shutil, "which", lambda _tool: "/usr/bin/udevadm")
    fake_runner.failures.add("udevadm")
    session = ImageSession(PluggedDisk("sda", "plugged"))
    transfer._create_partitions(ImagePlan(distribution="arch"), session)
    assert fake_runner.find("mkfs.vfat", "/dev/sda1") != []
