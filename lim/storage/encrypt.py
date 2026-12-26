from pathlib import Path

from lim.core import device as device_module
from lim.core import luks, runner, ui
from lim.core.device import Device, PluggedDisk
from lim.storage.common import (
    MAPPER_FOLDER,
    close_on_undo,
    mount_volume,
    restrict_volume_root,
)
from lim.storage.filesystem import UNREGISTERED_OPTIONS
from lim.storage.undo import Undo, stop_waits

HEAD_BYTES = 1024 * 1024
HALF_DONE = f"erased but not finished: {device_module.DO_NOT_USE} Start again to finish it."


def first_bytes(path: str) -> bytes:
    with Path(path).open("rb") as handle:
        return handle.read(HEAD_BYTES)


def watch_content(device: Device, undo: Undo) -> None:
    before = first_bytes(device.path)

    def lost() -> str | None:
        zeroed = device.path in device_module.overwritten
        if first_bytes(device.path) == before and not zeroed:
            return None
        return f"{device.path}, {HALF_DONE}"

    undo.report(lost, f"{device.path} in an unknown state")


def encrypt(disk: PluggedDisk, path: str, passphrase: str, undo: Undo) -> None:
    def drop_header() -> None:
        device_module.refuse_changed(disk)
        if luks.is_luks(path):
            runner.run(["wipefs", "--all", path], sudo=True)

    undo.add(drop_header, f'an empty LUKS volume; remove it with "wipefs --all {path}"')
    ui.info(f"Encrypting {path}...")
    runner.run(["cryptsetup", "luksFormat", path], input_text=f"{passphrase}\n", sudo=True)


def make_volume(flags: list[str], mapper_paths: list[str], undo: Undo) -> None:
    ready = 'an encrypted, empty volume that is not mounted; mount it with "lim --type mount"'
    with stop_waits():
        runner.run(["mkfs.btrfs", *flags, *mapper_paths], sudo=True)
        restrict_volume_root(mapper_paths[0], undo)
        undo.keep_the_result()
        undo.report(lambda: ready, ready)
        for path in mapper_paths:
            close_on_undo(path.removeprefix(MAPPER_FOLDER), undo)


def mount_new_volume(mapper_path: str, mount_path: str, undo: Undo) -> None:
    mount_volume(mapper_path, mount_path, [*UNREGISTERED_OPTIONS], undo)
