import contextlib
import os
from collections.abc import Iterator
from pathlib import Path

from lim.core import runner, ui
from lim.core.device import Device, PluggedDisk, hold_name, plugged_disk, refuse_changed
from lim.core.errors import LimError

BY_ID_DIRECTORY = Path("/dev/disk/by-id")
ERASES_DEVICE = "the whole device is erased"
REWRITES_BOOT = "rewrites the boot partition"
HOW_IT_STARTS = "Put the disk into the Raspberry Pi and switch it on: it waits for the passphrase."
HOW_IT_STARTS_WITH_TANG = (
    "Put the disk into the Raspberry Pi and switch it on: the Tang server unlocks it. While that "
    "server does not answer, it waits for the passphrase."
)


def by_id_aliases(device_path: str) -> list[str]:
    if not BY_ID_DIRECTORY.is_dir():
        return []
    target = Path(device_path).resolve()
    links = BY_ID_DIRECTORY.iterdir()
    return sorted(str(link) for link in links if link.resolve() == target)


def _by_id_line(device: Device) -> str:
    aliases = by_id_aliases(device.path)
    if aliases:
        return ", ".join(aliases)
    return f"none, kernel path only: {device.path}"


def _lsblk(options: str, columns: str, device: Device) -> str:
    return runner.output(["lsblk", options, columns, device.path])


def print_plan(device: Device, effect: str) -> None:
    ui.warning(f"Plan for {device.path}: {effect}.")
    ui.info(f"Device path : {device.path}")
    ui.info(f"By-id path  : {_by_id_line(device)}")
    ui.info(f"Model       : {_lsblk('-dno', 'MODEL', device)}")
    ui.info(f"Size        : {_lsblk('-dno', 'SIZE', device)}")
    ui.info("Current partitions:")
    ui.say(_lsblk("-o", "NAME,SIZE,FSTYPE,LABEL,MOUNTPOINT", device))


def confirm_plan(device: Device, effect: str) -> PluggedDisk:
    disk = plugged_disk(device)
    ui.say("")
    print_plan(disk, effect)
    answer = ui.ask(
        f"Type the device name {disk.name} to continue ({effect}), or only Enter to stop:"
    )
    if answer.removeprefix("/dev/") != disk.name:
        raise LimError(f"The typed name is not {disk.name}, so lim stops here.")
    hold_name(disk.path)
    refuse_changed(disk)
    return disk


@contextlib.contextmanager
def reserved(disk: PluggedDisk) -> Iterator[None]:
    refuse_changed(disk)
    try:
        descriptor = os.open(disk.path, os.O_RDONLY | os.O_EXCL)
    except OSError as exc:
        raise LimError(f"{disk.path} is not free ({exc.strerror}).") from exc
    try:
        yield
    finally:
        os.close(descriptor)
