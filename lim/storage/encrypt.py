from pathlib import Path

from lim.core import device as device_module
from lim.core import luks, runner, system
from lim.core.device import Device, PluggedDisk
from lim.storage.common import MAPPER_FOLDER, close_on_undo, mount_volume
from lim.storage.filesystem import UNREGISTERED_OPTIONS
from lim.storage.undo import Undo

HEAD_BYTES = 1024 * 1024


def first_bytes(path: str) -> bytes:
    with Path(path).open("rb") as handle:
        return handle.read(HEAD_BYTES)


def watch_content(device: Device, undo: Undo) -> None:
    before = first_bytes(device.path)

    def lost() -> str | None:
        if first_bytes(device.path) == before:
            return None
        return f"{device.path} without its old content and without a usable volume; start again"

    undo.add(lost, f"{device.path} in an unknown state")


def encrypt(disk: PluggedDisk, path: str, options: list[str], undo: Undo) -> None:
    def drop_header() -> None:
        device_module.refuse_changed(disk)
        if luks.is_luks(path):
            runner.run(["wipefs", "--all", path], sudo=True)

    undo.add(drop_header, f'an empty LUKS volume; remove it with "wipefs --all {path}"')
    runner.run(["cryptsetup", *options, "luksFormat", path], sudo=True)


def mount_new_volume(names: list[str], mount_path: str, undo: Undo) -> None:
    ready = 'an encrypted, empty volume that is not mounted; mount it with "lim --type mount"'
    with system.finish_first():
        undo.keep_the_result()
        undo.add(lambda: ready, ready)
        for name in names:
            close_on_undo(name, undo)
    mount_volume(f"{MAPPER_FOLDER}{names[0]}", mount_path, [*UNREGISTERED_OPTIONS], undo)
