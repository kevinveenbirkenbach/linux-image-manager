import os
import shlex
from dataclasses import replace
from pathlib import Path

from lim.core import device as device_module
from lim.core import luks, runner, system, ui, write_plan
from lim.core.device import Device
from lim.core.errors import LimError
from lim.storage import boot, encrypt, filesystem, tables
from lim.storage.common import (
    MAPPER_FOLDER,
    NAME_PREFIX,
    StorageTarget,
    close_mapping,
    identify,
    luks_below,
    make_mount_folder,
    mount_path_of,
    mount_volume,
    open_mapping,
    open_name,
    open_new_mapping,
    refuse_encrypted,
    run_fdisk,
    select_storage_target,
)
from lim.storage.crypttab import opened_by_its_key
from lim.storage.lock import one_at_a_time
from lim.storage.undo import undone_on_failure

BEFORE_UNPLUGGING = 'Before you unplug it, run "lim --type umount".'
CREATE_GPT_TABLE_INPUT = "g\nw\n"
CREATE_PARTITION_INPUT = "n\n\n\n\np\nw\n"
WIPE_OLD_SIGNATURES = ["--wipe", "always"]


@one_at_a_time()
def setup() -> None:
    system.require_tools("cryptsetup", "fdisk", "mkfs.btrfs")
    device = device_module.select_whole_disk()
    refuse_encrypted(device)
    disk = write_plan.confirm_plan(device, write_plan.ERASES_DEVICE)
    partition_path = disk.partition(1)
    zeros = device_module.ask_zeros(disk)
    passphrase = luks.ask_new_passphrase("you need it whenever you open the disk")
    ui.last_question()

    with undone_on_failure() as undo:
        encrypt.watch_content(disk, undo)
        device_module.overwrite_device(disk, zeros)
        device_module.start_writing(disk, device_module.ERASED)

        ui.info("Creating a new partition table; fdisk prints questions, and lim answers them...")
        run_fdisk(disk.path, CREATE_GPT_TABLE_INPUT, WIPE_OLD_SIGNATURES)
        ui.info("Creating the partition...")
        run_fdisk(disk.path, CREATE_PARTITION_INPUT, WIPE_OLD_SIGNATURES)

        encrypt.encrypt(disk, partition_path, passphrase, undo)
        target = identify(device, partition_path)
        mapper_path = open_new_mapping(target, undo, passphrase)

        ui.info("Creating the Btrfs file system...")
        encrypt.make_volume([], [mapper_path], undo)
        encrypt.mount_new_volume(mapper_path, target.mount_path, undo)

    ui.success(f"{disk.path} is encrypted and mounted on {target.mount_path}.")
    ui.info(BEFORE_UNPLUGGING)


def _missing_disk(
    path: str, volume: filesystem.Filesystem, mapper_path: str, mount_path: str, options: list[str]
) -> LimError:
    degraded = ",".join(["degraded", *options])
    command = shlex.join(["mount", "-o", degraded, mapper_path, mount_path])
    return LimError(
        f"{path} is unlocked and stays open. {len(volume.paths)} of {volume.total} disks of this "
        'RAID1 are open, so it is not mounted yet. Now run "lim --type mount" for the other disk '
        f'too. Only if that disk is lost, run "{command}" instead.'
    )


def _options(volume: filesystem.Filesystem, disks: dict[str, list[str] | None]) -> list[str]:
    options, restricted = volume.mount_options(), [*filesystem.UNREGISTERED_OPTIONS]
    if options == restricted or all(opened_by_its_key(row, path) for path, row in disks.items()):
        return options
    ui.warning(
        "lim could not open every disk of this file system with a key file from "
        f"{luks.CRYPTTAB_PATH}. Another disk can carry the same UUID, so lim adds nosuid,nodev to "
        f"the options of the line in {luks.FSTAB_PATH}: no program on it gets the rights of root."
    )
    return [*options, *restricted]


def _others(
    mapper_path: str, volume: filesystem.Filesystem
) -> dict[str, tuple[str, list[str] | None]]:
    crypttab = tables.read(luks.CRYPTTAB_PATH)
    below = {path: luks_below(path) for path in volume.paths if path != mapper_path}
    return {path: (disk[0], tables.registered_row(crypttab, *disk)) for path, disk in below.items()}


def _place(
    target: StorageTarget, mapper_path: str, volume: filesystem.Filesystem
) -> tuple[str, list[str]]:
    crypttab, fstab = tables.read(luks.CRYPTTAB_PATH), tables.read(luks.FSTAB_PATH)
    chosen = tables.registered_row(crypttab, target.luks_path, target.uuid)
    others = _others(mapper_path, volume)
    disks = dict(others.values())
    names = [f"{MAPPER_FOLDER}{row[0]}" if row else path for path, (_, row) in others.items()]
    volume = replace(volume, paths=(target.mapper_path, *names))
    known = all([*disks.values(), chosen or tables.fstab_rows(fstab, [target.mapper_path])])
    if known or not volume.in_fstab():
        unclear = volume.named_only_by_label()
        if unclear:
            ui.warning(unclear)
        return volume.mount_path(), _options(volume, {target.luks_path: chosen, **disks})
    unknown = (
        f"{luks.FSTAB_PATH} has a line for this file system, but {luks.CRYPTTAB_PATH} does "
        "not know every disk of it, so lim does not use that line. If the disk is yours, "
        'register it with "lim --type single-boot" or "lim --type raid1-boot".'
    )
    if os.path.realpath(target.mount_path) in tables.folders(fstab):
        raise LimError(unknown)
    ui.warning(unknown)
    return target.mount_path, [*filesystem.UNREGISTERED_OPTIONS]


def _name_the_old_folder(device: Device, mount_path: str) -> None:
    old = mount_path_of(f"{NAME_PREFIX}{device.name}")
    if old != mount_path and Path(old).is_dir():
        ui.warning(f"{old} is a folder of an older lim; this disk is on {mount_path}.")


@one_at_a_time()
def mount() -> None:
    system.require_tools("cryptsetup")
    target = select_storage_target()

    with undone_on_failure() as undo:
        mapper_path = open_mapping(target, undo, None)
        volume = filesystem.to_mount(mapper_path)
        if volume.mount_points:
            ui.success(f"Already mounted on {', '.join(volume.mount_points)}.")
            return
        mount_path, options = _place(target, mapper_path, volume)
        if volume.complete:
            volume.scan()
            mount_volume(mapper_path, mount_path, options, undo)
        else:
            make_mount_folder(mount_path, undo)

    if not volume.complete:
        raise _missing_disk(target.device.path, volume, mapper_path, mount_path, options)
    _name_the_old_folder(target.device, mount_path)
    ui.success(f"{target.device.path} is mounted on {mount_path}.")
    ui.info(BEFORE_UNPLUGGING)


def _lock(path: str, left: list[str]) -> None:
    try:
        close_mapping(path.removeprefix(MAPPER_FOLDER))
    except LimError as exc:
        if not left:
            raise
        raise LimError(
            f"{exc} {', '.join(left)} of the same RAID1 is still open too, so unplug none of its "
            "disks."
        ) from exc


@one_at_a_time()
def umount() -> None:
    system.require_tools("cryptsetup")
    target = select_storage_target()
    name = open_name(target.luks_path)
    if name is None:
        ui.success(f"{target.luks_path} is not open; nothing to do.")
        return

    chosen = f"{MAPPER_FOLDER}{name}"
    volume = filesystem.volume_on(chosen)
    for mount_point in reversed(volume.mount_points):
        ui.info(f"Unmounting {mount_point}...")
        runner.run(["umount", mount_point], sudo=True)
    chosen_last = sorted(volume.paths, key=chosen.__eq__)
    for number, path in enumerate(chosen_last, start=1):
        _lock(path, chosen_last[number:])

    if len(volume.paths) > 1:
        ui.success("Both disks are unmounted and locked. You can unplug them now.")
    else:
        ui.success("The disk is unmounted and locked. You can unplug it now.")


@one_at_a_time()
def mount_on_boot() -> None:
    system.require_tools("cryptsetup")
    boot.register([select_storage_target()], "the disk")
