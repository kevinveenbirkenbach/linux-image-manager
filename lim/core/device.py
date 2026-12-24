import os
import stat as stat_module
import sys
from dataclasses import dataclass
from pathlib import Path

from lim.core import runner, ui
from lim.core.errors import LimError

SYS_BLOCK_PATH = Path("/sys/block")
SYS_CLASS_BLOCK_PATH = Path("/sys/class/block")
BASE_TYPES = ("disk", "loop")
MOST_DIGITS = 18
WHOLE_DISK = sys.maxsize

WITHOUT_RAM_AND_LOOP = ["-e", "1,7"]
SHOWN = ["-o", "NAME,SIZE,TRAN,MODEL"]
DO_NOT_USE = "do not use it yet, and old files may still be on it."
ERASED = f"is not finished, and lim has begun to erase it: {DO_NOT_USE}"
CHANGED = "is changed but not finished, so its system may not start."
_unfinished: dict[str, str] = {}
overwritten: set[str] = set()


def optimal_blocksize(name: str, sys_block_path: Path) -> str:
    size_path = sys_block_path / name / "queue" / "physical_block_size"
    try:
        return str(64 * int(size_path.read_text().strip()))
    except (OSError, ValueError):
        return "4096"


@dataclass(frozen=True)
class Device:
    name: str

    @property
    def path(self) -> str:
        return f"/dev/{self.name}"

    @property
    def optimal_blocksize(self) -> str:
        return optimal_blocksize(self.name, SYS_BLOCK_PATH)

    def partition(self, number: int) -> str:
        if self.name[-1].isdigit():
            return f"{self.path}p{number}"
        return f"{self.path}{number}"


@dataclass(frozen=True)
class PluggedDisk(Device):
    sequence: str


def is_block_device(path: str) -> bool:
    try:
        return stat_module.S_ISBLK(Path(path).stat().st_mode)
    except OSError:
        return False


def base_devices(path: str) -> frozenset[str]:
    tree = runner.output(["lsblk", "-nrpso", "NAME,TYPE", path])
    pairs = (line.split() for line in tree.splitlines())
    return frozenset(name for name, kind in pairs if kind in BASE_TYPES)


def root_disks() -> frozenset[str]:
    source = runner.output(["findmnt", "-nvo", "SOURCE", "/"])
    if not source.startswith("/dev/"):
        return frozenset()
    if not is_block_device(source):
        source = "/dev/block/" + runner.output(["findmnt", "-nvo", "MAJ:MIN", "/"])
    return base_devices(source)


def refuse_root_disk(device: Device) -> None:
    shared = root_disks() & base_devices(device.path)
    if shared:
        raise LimError(
            f"{device.path} cannot be used: {', '.join(sorted(shared))} is the disk holding "
            "the running system."
        )


def _typed_device() -> Device:
    while True:
        answer = ui.ask("Which disk? Type its device name, such as sda:")
        typed = Path("/dev", answer)
        device = Device(os.path.relpath(typed.resolve(), "/dev"))
        if answer and is_block_device(device.path):
            return device
        known = f"This machine has no disk {typed}. " if answer else ""
        ui.ask_again(f"{known}Type a device name from the list above.")


def _select(title: str, lsblk: list[str]) -> Device:
    ui.info(title)
    ui.say(runner.output([*lsblk, *WITHOUT_RAM_AND_LOOP, *SHOWN], check=False))
    device = _typed_device()
    refuse_root_disk(device)
    ui.info(f"Selected: {device.path}")
    return device


def select_device() -> Device:
    return _select("Disks of this machine and their partitions:", ["lsblk"])


def select_whole_disk() -> Device:
    while True:
        device = _select("Disks of this machine:", ["lsblk", "-d"])
        if not (SYS_CLASS_BLOCK_PATH / device.name / "partition").exists():
            return device
        ui.ask_again(f"{device.path} is one partition; this command needs the whole disk.")


def ask_zeros(device: Device) -> int:
    block = int(device.optimal_blocksize)
    ui.info(
        "Without zeros, old files can stay readable on the disk; with them, a big disk takes long. "
        f"A number overwrites only so many blocks of {block} bytes at its start."
    )
    while True:
        answer = ui.ask(
            f"Should {device.path} be overwritten with zeros first? (y/N/number of blocks)"
        ).lower()
        if answer in ui.NO:
            return 0
        if answer in ui.YES:
            return WHOLE_DISK
        if answer.isdecimal() and len(answer) <= MOST_DIGITS:
            return int(answer) * block
        ui.ask_again("Answer y, n or a number of blocks; Enter alone means n.")


def overwrite_device(disk: PluggedDisk, wanted: int) -> None:
    if not wanted:
        refuse_changed(disk)
        return
    start_writing(disk, ERASED)
    overwritten.add(disk.path)
    size = int(runner.output(["blockdev", "--getsize64", disk.path], sudo=True))
    runner.run(
        [
            "dd",
            "if=/dev/zero",
            f"of={disk.path}",
            f"bs={disk.optimal_blocksize}",
            "iflag=count_bytes",
            f"count={min(wanted, size)}",
            "status=progress",
        ],
        sudo=True,
        error_msg=f"Overwriting {disk.path} failed.",
    )
    runner.sync_disks()


def blkid_value(path: str, tag: str) -> str:
    return runner.output(["blkid", path, "-s", tag, "-o", "value"], sudo=True, check=False)


def is_mounted(path_fragment: str) -> bool:
    mounts = runner.output(["mount"], check=False)
    return any(path_fragment in line for line in mounts.splitlines())


def has_mounts(device_path: str) -> bool:
    tree = runner.output(["lsblk", "-nr", "-o", "MOUNTPOINT", device_path], check=False)
    return any(line.strip() for line in tree.splitlines())


def busy_reason(path: str) -> str:
    try:
        os.close(os.open(path, os.O_RDONLY | os.O_EXCL))
    except OSError as exc:
        return str(exc.strerror)
    return ""


def refuse_in_use(device: Device) -> None:
    if has_mounts(device.path):
        raise LimError(
            f"{device.path} is already mounted, so it is in use. Unmount it first: "
            f"umount {device.path}* (a disk that lim mounted: lim --type umount)."
        )
    reason = busy_reason(device.path)
    if reason:
        raise LimError(
            f"{device.path} is not free ({reason}). If swap, LUKS, LVM, RAID, btrfs or ZFS "
            "uses it, release that first."
        )


def disk_sequence(path: str) -> str:
    node = (SYS_CLASS_BLOCK_PATH / Path(path).resolve().name).resolve()
    disk = node.parent if (node / "partition").exists() else node
    try:
        return (disk / "diskseq").read_text().strip()
    except OSError as exc:
        raise LimError(
            f"The kernel does not tell which disk {path} is ({exc}); lim needs Linux 5.15 or newer."
        ) from exc


def plugged_disk(device: Device) -> PluggedDisk:
    refuse_in_use(device)
    return PluggedDisk(device.name, disk_sequence(device.path))


def refuse_changed(disk: PluggedDisk) -> None:
    if plugged_disk(disk) != disk:
        raise LimError(
            f"{disk.path} is no longer the disk you confirmed: it was unplugged or swapped. "
            "Start again."
        )


def mark(disk: Device, state: str) -> None:
    _unfinished[disk.path] = state


def start_writing(disk: PluggedDisk, state: str) -> None:
    refuse_changed(disk)
    mark(disk, state)


def mark_changed(disk: Device) -> None:
    if disk.path not in _unfinished:
        mark(disk, CHANGED)


def unfinished() -> dict[str, str]:
    return dict(_unfinished)


def hold_name(path: str) -> None:
    try:
        os.open(path, os.O_RDONLY)
    except OSError as exc:
        raise LimError(f"{path} is gone ({exc}). Plug the disk in and start again.") from exc


def select_unmounted_device() -> Device:
    device = select_whole_disk()
    refuse_in_use(device)
    return device
