from lim.core import device as device_module
from lim.core import luks, runner, ui, write_plan
from lim.core.device import Device
from lim.core.errors import LimError
from lim.storage import boot, encrypt, filesystem
from lim.storage.common import (
    identify,
    open_mapping,
    refuse_encrypted,
    restrict_volume_root,
    select_storage_target,
)
from lim.storage.lock import one_at_a_time
from lim.storage.undo import undone_on_failure


def _refuse_same(first: str, second: str) -> None:
    if first == second:
        raise LimError(f"A RAID1 needs two disks; {first} was chosen twice.")


def _select_devices() -> tuple[Device, Device]:
    ui.info("RAID1 partition 1...")
    first = device_module.select_device()
    refuse_encrypted(first)
    ui.info("RAID1 partition 2...")
    second = device_module.select_device()
    refuse_encrypted(second)
    _refuse_same(first.path, second.path)
    if device_module.base_devices(first.path) & device_module.base_devices(second.path):
        raise LimError(
            f"A RAID1 needs two disks; {first.path} and {second.path} are parts of the same one."
        )
    return first, second


@one_at_a_time()
def setup() -> None:
    disks = [
        write_plan.confirm_plan(device, write_plan.ERASES_DEVICE) for device in _select_devices()
    ]

    with undone_on_failure() as undo:
        for disk in disks:
            encrypt.watch_content(disk, undo)
        for disk in disks:
            ui.info(f"Encrypting {disk.path}...")
            device_module.refuse_changed(disk)
            encrypt.encrypt(disk, disk.path, [], undo)

        targets = [identify(disk, disk.path) for disk in disks]
        mapper_paths = [open_mapping(target, undo, None) for target in targets]
        for mapper_path in mapper_paths:
            runner.run(["cryptsetup", "status", mapper_path], sudo=True)

        runner.run(["mkfs.btrfs", "-m", "raid1", "-d", "raid1", *mapper_paths], sudo=True)
        restrict_volume_root(mapper_paths[0], undo)
        mount_path = filesystem.inspect(mapper_paths[0]).mount_path()
        encrypt.mount_new_volume([target.mapper_name for target in targets], mount_path, undo)

    ui.success("Encryption successfull :)")


def _show_luks_devices() -> None:
    for name in runner.output(["lsblk", "-dno", "NAME"], check=False).split():
        if luks.is_luks(f"/dev/{name}"):
            ui.info(f"/dev/{name} is a LUKS encrypted storage device.")


@one_at_a_time()
def mount_on_boot() -> None:
    ui.info("Activate Automount raid1 encrypted storages...")
    _show_luks_devices()

    ui.info("RAID1 partition 1...")
    first = select_storage_target()
    ui.info("RAID1 partition 2...")
    second = select_storage_target()
    _refuse_same(first.luks_path, second.luks_path)

    boot.register([first, second])

    ui.success("Installation finished. Please restart :)")
