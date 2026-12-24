import shlex
from dataclasses import replace
from pathlib import Path

from lim.core import device as device_module
from lim.core import runner, ui, write_plan
from lim.core.device import Device
from lim.core.errors import LimError
from lim.storage import boot, encrypt, filesystem
from lim.storage.common import (
    MAPPER_FOLDER,
    NAME_PREFIX,
    close_mapping,
    identify,
    make_mount_folder,
    mount_path_of,
    mount_volume,
    open_mapping,
    open_name,
    refuse_encrypted,
    restrict_volume_root,
    select_storage_target,
)
from lim.storage.lock import one_at_a_time
from lim.storage.undo import undone_on_failure

CREATE_GPT_TABLE_INPUT = "g\nw\n"
CREATE_PARTITION_INPUT = "n\n\n\n\np\nw\n"


@one_at_a_time()
def setup() -> None:
    print("Setups disk encryption")
    device = device_module.select_device()
    refuse_encrypted(device)
    disk = write_plan.confirm_plan(device, write_plan.ERASES_DEVICE)
    partition_path = disk.partition(1)

    with undone_on_failure() as undo:
        encrypt.watch_content(disk, undo)
        device_module.overwrite_device(disk)

        ui.info("Creating new GPT partition table...")
        runner.run(
            ["fdisk", "--wipe", "always", disk.path], input_text=CREATE_GPT_TABLE_INPUT, sudo=True
        )
        ui.info("Creating partition table...")
        runner.run(
            ["fdisk", "--wipe", "always", disk.path], input_text=CREATE_PARTITION_INPUT, sudo=True
        )

        ui.info(f"Encrypt {disk.path}...")
        encrypt.encrypt(disk, partition_path, ["-v", "-y"], undo)
        target = identify(device, partition_path)
        open_mapping(target, undo, None)

        ui.info("Create btrfs file system...")
        runner.run(["mkfs.btrfs", target.mapper_path], sudo=True)
        restrict_volume_root(target.mapper_path, undo)
        encrypt.mount_new_volume([target.mapper_name], target.mount_path, undo)

    ui.success("Encryption successfull :)")


def _missing_disk(volume: filesystem.Filesystem, mapper_path: str, mount_path: str) -> LimError:
    options = ",".join(["degraded", *volume.mount_options()])
    command = shlex.join(["mount", "-o", options, mapper_path, mount_path])
    return LimError(
        f"{len(volume.paths)} of {volume.total} disks of this RAID1 are open, so it is not "
        'mounted. If the other disk is plugged in, run "lim --type mount" for it too; if it is '
        f'lost, run "{command}".'
    )


def _name_the_old_folder(device: Device, mount_path: str) -> None:
    old = mount_path_of(f"{NAME_PREFIX}{device.name}")
    if old != mount_path and Path(old).is_dir():
        ui.warning(f"{old} is a folder of an older lim; this disk is on {mount_path}.")


@one_at_a_time()
def mount() -> None:
    print("Mounts encrypted storages")
    target = select_storage_target()

    with undone_on_failure() as undo:
        mapper_path = open_mapping(target, undo, None)
        volume = filesystem.to_mount(mapper_path)
        if volume.total == 1:
            volume = replace(volume, paths=(target.mapper_path,))
        mount_path = volume.mount_path()
        if not volume.mount_points and volume.complete:
            volume.scan()
            mount_volume(mapper_path, mount_path, volume.mount_options(), undo)
        elif not volume.mount_points:
            make_mount_folder(mount_path, undo)

    if volume.mount_points:
        ui.success(f"Already mounted on {', '.join(volume.mount_points)}.")
        return
    if not volume.complete:
        raise _missing_disk(volume, mapper_path, mount_path)
    _name_the_old_folder(target.device, mount_path)
    ui.success(f"Mounting on {mount_path} successfull :)")


@one_at_a_time()
def umount() -> None:
    print("Unmount encrypted storages")
    target = select_storage_target()
    name = open_name(target.luks_path)
    if name is None:
        ui.success(f"{target.luks_path} is not open; nothing to do.")
        return

    chosen = f"{MAPPER_FOLDER}{name}"
    volume = filesystem.inspect(chosen)
    for mount_point in reversed(volume.mount_points):
        ui.info(f"Unmount {mount_point}...")
        runner.run(["umount", mount_point], sudo=True)
    chosen_last = sorted(volume.paths, key=chosen.__eq__)
    for path in chosen_last:
        close_mapping(path.removeprefix(MAPPER_FOLDER))

    ui.success("Successfull :)")


@one_at_a_time()
def mount_on_boot() -> None:
    print("Automount encrypted storages")
    boot.register([select_storage_target()])

    ui.success("Installation finished. Please restart :)")
