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
RESTORED = "holds the complete backup, but this run did not end as planned."
PARTLY_RESTORED = "may hold only a part of the backup, so do not use it yet."


def _ask_image(purpose: str, plain_name: str) -> Path:
    while True:
        typed = ui.ask(f"{purpose} lim adds .img and {plain_name} {Path.cwd()}:")
        if typed:
            return system.user_path(f"{typed.removesuffix('.img')}.img")
        ui.ask_again("Type the name of a file, such as card.img.")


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
        error_msg='"dd" failed. Its message above names the reason.',
    )


def _is_file(path: Path, descriptor: int) -> bool:
    return os.path.lexists(path) and os.path.samestat(path.lstat(), os.fstat(descriptor))


def _give_its_name(new: int, partial: Path, image: Path) -> None:
    exactly = "--no-target-directory"
    linked = runner.succeeds(["ln", "--logical", exactly, runner.opened(new), str(image)])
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
        _transfer(disk.path, runner.opened(new), "fsync")
        device_module.refuse_changed(disk)
        copied = os.fstat(new).st_size
        if copied != size:
            raise LimError(f"Only {copied} of {size} bytes of {disk.path} were copied.")
        _give_its_name(new, partial, image)
        runner.sync_disks()


@one_at_a_time()
def run_backup() -> None:
    disk = device_module.plugged_disk(device_module.select_device())
    size = _size(disk)
    image = _ask_image("Name of the new image file?", "puts a plain name into")
    _refuse_existing(image)
    _refuse_unfinished(image)
    _refuse_full_folder(image, size)

    ui.info(f"lim copies {size // MIB} MiB from {disk.path} to {image}.")
    ui.ask("Press Enter to start the copy, or Ctrl+C to stop.")

    ui.info("Copying; this takes a while...")
    _copy(disk, image, size)

    ui.success(f"The backup is complete: {image}")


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
    complete = f"the complete backup {image} on {disk.path}"
    ui.info("Writing the image back; this takes a while...")
    with write_plan.reserved(disk), undone_on_failure() as undo:
        refuse_another_image()
        device_module.mark(disk, PARTLY_RESTORED)
        undo.report(lambda: unfinished, unfinished)
        _transfer(runner.opened(source), disk.path, "nocreat,fsync")
        refuse_another_image()
        with system.finish_first():
            undo.keep_the_result()
            undo.report(lambda: complete, complete)
            device_module.mark(disk, RESTORED)
        runner.sync_disks()
    if not runner.succeeds(["blockdev", "--rereadpt", disk.path], sudo=True):
        ui.warning(
            f"Linux may still use the old partitions of {disk.path}. Unplug the disk and plug it "
            "in again before you mount it."
        )


@one_at_a_time()
def run_restore() -> None:
    device = device_module.select_device()
    image = _ask_image("Name of the image file to write back?", "looks for a plain name in")
    if not image.is_file():
        raise LimError(f"There is no file {image}. Start again with the right name.")
    with image.open("rb") as source:
        _restore(device, image, source.fileno())

    ui.success(
        f"{image} is back on {device.path}. Never plug in this disk and the original at the same "
        "time: Linux takes them for one disk."
    )
