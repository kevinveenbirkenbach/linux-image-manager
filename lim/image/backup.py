import contextlib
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


def _opened(descriptor: int) -> str:
    return f"/proc/{os.getpid()}/fd/{descriptor}"


def _is_file(path: Path, descriptor: int) -> bool:
    return os.path.lexists(path) and os.path.samestat(path.lstat(), os.fstat(descriptor))


def _give_its_name(new: int, partial: Path, image: Path) -> None:
    exactly = "--no-target-directory"
    linked = runner.succeeds(["ln", "--logical", exactly, _opened(new), str(image)])
    if not linked and _is_file(partial, new):
        runner.run(["mv", "--no-clobber", exactly, str(partial), str(image)], check=False)
    if not _is_file(image, new):
        raise LimError(
            f"The copy did not become {image}: another program made that name or replaced "
            f"{partial}."
        )
    if _is_file(partial, new):
        partial.unlink()


def _copy(disk: PluggedDisk, image: Path, size: int) -> None:
    partial = _partial(image)

    def drop() -> str | None:
        unfinished = _is_file(partial, new)
        if unfinished:
            partial.unlink()
        if _is_file(image, new):
            return f"the complete backup {image}"
        if not unfinished:
            raise LimError("another program replaced or removed it")
        return None

    with contextlib.ExitStack() as descriptors, undone_on_failure() as undo:
        with system.finish_first():
            new = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            descriptors.callback(os.close, new)
            undo.add(drop, f"the unfinished {partial}")
        device_module.refuse_changed(disk)
        _transfer(disk.path, _opened(new), "fsync")
        device_module.refuse_changed(disk)
        copied = os.fstat(new).st_size
        if copied != size:
            raise LimError(f"Only {copied} of {size} bytes of {disk.path} were copied.")
        _give_its_name(new, partial, image)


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


def _size_and_time(source: int) -> tuple[int, int]:
    status = os.fstat(source)
    return status.st_size, status.st_mtime_ns


def _refuse_unfit(image: Path, size: int, device: Device) -> None:
    room = _size(device)
    if not 0 < size <= room:
        raise LimError(f"{image} has {size} bytes, {device.path} has room for {room}.")
    if size < room:
        ui.warning(f"The last {room - size} bytes of {device.path} keep their old content.")


def _restore(device: Device, image: Path, source: int) -> None:
    before = _size_and_time(source)
    _refuse_unfit(image, before[0], device)
    disk = write_plan.confirm_plan(device, f"the device is overwritten with {image}")

    def refuse_another_image() -> None:
        if _size_and_time(source) != before:
            raise LimError(f"{image} was changed after lim had looked at it.")

    unfinished = (
        f'{disk.path}, which may hold only a part of the backup; run "lim --type restore" again'
    )
    with undone_on_failure() as undo:
        device_module.refuse_changed(disk)
        refuse_another_image()
        undo.add(lambda: unfinished, unfinished)
        _transfer(_opened(source), disk.path, "nocreat,fsync")
        refuse_another_image()
    runner.sync_disks()
    if not runner.succeeds(["blockdev", "--rereadpt", disk.path], sudo=True):
        ui.warning(
            f"Linux may still use the old partitions of {disk.path}. Unplug the device and plug it "
            "in again before you mount it."
        )


@one_at_a_time()
def run_restore() -> None:
    ui.info("Restoring a backup image to a memory device...")
    device = device_module.select_device()
    image = _ask_image("the image to restore,")
    if not image.is_file():
        raise LimError(f"{image} is no backup image.")
    with image.open("rb") as source:
        _restore(device, image, source.fileno())

    ui.success(f"{image} is back on {device.path}. Never use it together with a copy of itself.")
