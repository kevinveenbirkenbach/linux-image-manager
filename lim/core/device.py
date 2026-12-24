import contextlib
import os
import stat as stat_module
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from lim.core import runner, ui
from lim.core.errors import LimError

SYS_BLOCK_PATH = Path("/sys/block")
SYS_CLASS_BLOCK_PATH = Path("/sys/class/block")
BASE_TYPES = ("disk", "loop")

PARTITION_TABLE_INFO = """\
##########################################################################################
Note on Partition Table Deletion:
---------------------------------------------
• MBR (Master Boot Record):
  - Typically occupies the first sector (512 bytes), i.e., 1 block.

• GPT (GUID Partition Table):
  - Uses a protective MBR (1 block), a GPT header (1 block),
    and usually a partition entry array that takes up about 32 blocks.
  - Total: approximately 34 blocks (assuming a 512-byte block size).

Recommendation: For deleting a GPT partition table, use a block size of 512 bytes
                and overwrite at least 34 blocks to ensure the entire table is cleared.
##########################################################################################"""


def optimal_blocksize(name: str, sys_block_path: Path) -> str:
    size_path = sys_block_path / name / "queue" / "physical_block_size"
    try:
        return str(64 * int(size_path.read_text().strip()))
    except (OSError, ValueError):
        return "4K"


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
            f"{device.path} is {', '.join(sorted(shared))}, the disk holding "
            "the running system; refusing to use it."
        )


def select_device() -> Device:
    ui.info("Available devices:")
    runner.run(["lsblk", "-o", "NAME,SIZE,TYPE,MODEL"], check=False)
    answer = ui.ask("Please type in the name of the device: /dev/")
    typed = Path("/dev", answer)
    device = Device(os.path.relpath(typed.resolve(), "/dev"))
    if not answer or not is_block_device(device.path):
        raise LimError(f"{typed} is not a valid device.")
    refuse_root_disk(device)
    ui.info(f"Device path set to: {device.path}")
    ui.info(f"Optimal blocksize set to: {device.optimal_blocksize}")
    return device


def overwrite_device(device: PluggedDisk) -> None:
    print(PARTITION_TABLE_INFO)
    answer = ui.ask(
        f"Should {device.path} be overwritten with zeros before copying? (y/N/block count)"
    )
    refuse_changed(device)
    if answer == "y":
        ui.info("Overwriting entire device...")
        runner.run(
            [
                "dd",
                "if=/dev/zero",
                f"of={device.path}",
                f"bs={device.optimal_blocksize}",
                "status=progress",
            ],
            sudo=True,
            error_msg=f"Overwriting {device.path} failed.",
        )
        runner.sync_disks()
    elif answer in ("", "N"):
        ui.info("Skipping Overwriting...")
    elif answer.isdigit():
        ui.info(f"Overwriting {answer} blocks...")
        runner.run(
            [
                "dd",
                "if=/dev/zero",
                f"of={device.path}",
                f"bs={device.optimal_blocksize}",
                f"count={answer}",
                "status=progress",
            ],
            sudo=True,
            error_msg=f"Overwriting {device.path} failed.",
        )
        runner.sync_disks()
    else:
        raise LimError("Invalid input. Block count must be a number.")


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
            f'Device {device.path} is allready mounted. Umount with "umount {device.path}*".'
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


def hold_name(path: str) -> None:
    try:
        os.open(path, os.O_RDONLY)
    except OSError as exc:
        raise LimError(f"{path} is gone ({exc}). Plug the disk in and start again.") from exc


def select_unmounted_device() -> Device:
    device = select_device()
    refuse_in_use(device)
    return device
