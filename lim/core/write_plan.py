from pathlib import Path

from lim.core import runner, ui
from lim.core.device import Device, PluggedDisk, hold_name, plugged_disk, refuse_changed
from lim.core.errors import LimError

BY_ID_DIRECTORY = Path("/dev/disk/by-id")
ERASES_DEVICE = "the whole device is erased"
REWRITES_BOOT = "rewrites the boot partition"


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
    print(_lsblk("-no", "NAME,SIZE,FSTYPE,LABEL,MOUNTPOINT", device))


def confirm_plan(device: Device, effect: str) -> PluggedDisk:
    disk = plugged_disk(device)
    print_plan(disk, effect)
    answer = ui.ask(f"Type the device name {disk.name} to continue:")
    if answer.removeprefix("/dev/") != disk.name:
        raise LimError(f"Typed name did not match {disk.name}; aborting.")
    refuse_changed(disk)
    hold_name(disk.path)
    return disk
