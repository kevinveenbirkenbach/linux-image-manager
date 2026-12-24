import os
import shutil
from pathlib import Path

from lim.core import device as device_module
from lim.core import runner, system, ui, write_plan
from lim.core.device import Device, PluggedDisk
from lim.core.errors import LimError
from lim.storage.lock import one_at_a_time
from lim.storage.undo import undone_on_failure

MIB = 1024 * 1024


def _ask_image(purpose: str) -> Path:
    working_dir = Path.cwd()
    typed = ""
    while not typed:
        typed = ui.ask(f"Please type in {purpose} path+name relative to {working_dir}:")
    return working_dir / f"{typed.removesuffix('.img')}.img"


def _size(device: Device) -> int:
    return int(runner.output(["lsblk", "-bdno", "SIZE", device.path]))


def _partial(image: Path) -> Path:
    return image.with_name(f"{image.name}.part")


def _refuse_existing(image: Path) -> None:
    if os.path.lexists(image):
        raise LimError(f"{image} already exists; lim never overwrites a backup. Use another name.")


def _refuse_unfinished(image: Path) -> None:
    if os.path.lexists(_partial(image)):
        raise LimError(
            f"{_partial(image)} belongs to a backup that did not finish; remove it first."
        )


def _refuse_full_folder(image: Path, size: int) -> None:
    if not image.parent.is_dir():
        raise LimError(f"The folder {image.parent} does not exist.")
    free = shutil.disk_usage(image.parent).free
    if free < size:
        raise LimError(
            f"{image.parent} has {free // MIB} MiB free, the backup needs {size // MIB} MiB."
        )


def _transfer(source: str, target: str, conversion: str) -> None:
    runner.run(
        ["dd", f"if={source}", f"of={target}", "bs=1M", f"conv={conversion}", "status=progress"],
        sudo=True,
        error_msg='"dd" failed.',
    )


def _copy(disk: PluggedDisk, image: Path, size: int) -> None:
    partial = _partial(image)

    def drop() -> str | None:
        if image.exists() and not partial.exists():
            return f"the complete backup {image}"
        partial.unlink()
        return None

    with undone_on_failure() as undo:
        with system.finish_first():
            new = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            undo.add(drop, f"the unfinished {partial}")
        device_module.refuse_changed(disk)
        _transfer(disk.path, f"/proc/{os.getpid()}/fd/{new}", "fsync")
        device_module.refuse_changed(disk)
        copied = os.fstat(new).st_size
        if copied != size:
            raise LimError(f"Only {copied} of {size} bytes of {disk.path} were copied.")
        _refuse_existing(image)
        os.close(new)
        partial.rename(image)


@one_at_a_time()
def run_backup() -> None:
    ui.info("Backupscript for memory devices started...")
    print()
    disk = device_module.plugged_disk(device_module.select_device())
    size = _size(disk)
    image = _ask_image("backup image")
    _refuse_existing(image)
    _refuse_unfinished(image)
    _refuse_full_folder(image, size)

    ui.info(f"Input file: {disk.path}")
    ui.info(f"Output file: {image}")
    ui.ask('Please confirm by pushing "Enter". To cancel use "Ctrl + C"')

    ui.info("Imagetransfer starts. This can take a while...")
    _copy(disk, image, size)
    runner.sync_disks()

    ui.success("Imagetransfer successfull.")


def _refuse_unfit(image: Path, device: Device) -> None:
    if not image.is_file():
        raise LimError(f"{image} is no backup image.")
    size, room = image.stat().st_size, _size(device)
    if not 0 < size <= room:
        raise LimError(f"{image} has {size} bytes, {device.path} has room for {room}.")


@one_at_a_time()
def run_restore() -> None:
    ui.info("Restoring a backup image to a memory device...")
    device = device_module.select_device()
    image = _ask_image("the image to restore,")
    _refuse_unfit(image, device)
    kept = _size(device) - image.stat().st_size
    if kept:
        ui.warning(f"The last {kept} bytes of {device.path} keep their old content.")
    disk = write_plan.confirm_plan(device, f"the device is overwritten with {image}")

    unfinished = f'{disk.path} with only a part of the backup; run "lim --type restore" again'
    with undone_on_failure() as undo:
        device_module.refuse_changed(disk)
        undo.add(lambda: unfinished, unfinished)
        _transfer(str(image), disk.path, "nocreat,fsync")
    runner.sync_disks()
    runner.run(["blockdev", "--rereadpt", disk.path], sudo=True, check=False)

    ui.success(f"{image} is back on {disk.path}. Never use it together with a copy of itself.")
