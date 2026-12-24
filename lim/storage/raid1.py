from lim.core import device as device_module
from lim.core import luks, runner, system, ui, write_plan
from lim.core.device import Device
from lim.storage import boot, encrypt, filesystem
from lim.storage.common import (
    StorageTarget,
    identify,
    open_new_mapping,
    refuse_encrypted,
    restrict_volume_root,
    select_storage_target,
)
from lim.storage.lock import one_at_a_time
from lim.storage.undo import undone_on_failure

FIRST, SECOND = "The first disk of the RAID1:", "The second disk of the RAID1:"


def _shares_a_disk(first: Device, second: Device) -> bool:
    if first.path == second.path:
        return True
    shared = device_module.base_devices(first.path) & device_module.base_devices(second.path)
    return bool(shared)


def _ask_for_another(first: str, second: str) -> None:
    same = (
        f"You chose {first} twice"
        if first == second
        else f"{second} is on the same disk as {first}"
    )
    ui.ask_again(f"{same}. A RAID1 needs two different disks.")


def _select_devices() -> tuple[Device, Device]:
    ui.info(FIRST)
    first = device_module.select_device()
    refuse_encrypted(first)
    ui.info(SECOND)
    second = device_module.select_device()
    while _shares_a_disk(first, second):
        _ask_for_another(first.path, second.path)
        second = device_module.select_device()
    refuse_encrypted(second)
    return first, second


@one_at_a_time()
def setup() -> None:
    system.require_tools("btrfs", "cryptsetup", "mkfs.btrfs")
    disks = [
        write_plan.confirm_plan(device, write_plan.ERASES_DEVICE) for device in _select_devices()
    ]
    passphrase = luks.ask_new_passphrase("one for both disks; you need it whenever you open them")
    ui.last_question()

    with undone_on_failure() as undo:
        for disk in disks:
            device_module.refuse_changed(disk)
            encrypt.watch_content(disk, undo)
        for disk in disks:
            device_module.start_writing(disk, device_module.ERASED)
            encrypt.encrypt(disk, disk.path, passphrase, undo)

        targets = [identify(disk, disk.path) for disk in disks]
        mapper_paths = [open_new_mapping(target, undo, passphrase) for target in targets]
        for mapper_path in mapper_paths:
            runner.run(["cryptsetup", "status", mapper_path], sudo=True)

        runner.run(["mkfs.btrfs", "-m", "raid1", "-d", "raid1", *mapper_paths], sudo=True)
        restrict_volume_root(mapper_paths[0], undo)
        mount_path = filesystem.inspect(mapper_paths[0]).mount_path()
        encrypt.mount_new_volume([target.mapper_name for target in targets], mount_path, undo)

    ui.success(f"Both disks are encrypted, and the RAID1 is mounted on {mount_path}.")
    ui.info('Before you unplug them, run "lim --type umount".')


def _show_luks_devices() -> None:
    for name in runner.output(["lsblk", "-dno", "NAME"], check=False).split():
        if luks.is_luks(f"/dev/{name}"):
            ui.info(f"/dev/{name} is encrypted with LUKS.")


def _select_targets() -> list[StorageTarget]:
    ui.info(FIRST)
    first = select_storage_target()
    ui.info(SECOND)
    second = select_storage_target()
    while second.luks_path == first.luks_path:
        _ask_for_another(first.device.path, second.device.path)
        second = select_storage_target()
    return [first, second]


@one_at_a_time()
def mount_on_boot() -> None:
    system.require_tools("btrfs", "cryptsetup")
    _show_luks_devices()
    boot.register(_select_targets(), "the RAID1")
