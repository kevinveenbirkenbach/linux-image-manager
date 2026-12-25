import re
import shlex
import shutil
import tempfile
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from lim.core import device as device_module
from lim.core import luks, runner, system, ui
from lim.core.device import Device
from lim.core.errors import LimError
from lim.storage import tables, volume_group
from lim.storage.undo import Undo

MAPPER_FOLDER = "/dev/mapper/"
NAME_PREFIX = "encrypteddrive-"
MOUNT_ROOT = Path("/media")
UDEV_SECONDS = 30


@dataclass(frozen=True)
class StorageTarget:
    device: Device
    luks_path: str
    uuid: str
    mapper_name: str

    @property
    def mapper_path(self) -> str:
        return f"{MAPPER_FOLDER}{self.mapper_name}"

    @property
    def mount_path(self) -> str:
        return mount_path_of(self.mapper_name)


def mount_path_of(name: str) -> str:
    return str(MOUNT_ROOT / name)


def own_name(luks_uuid: str) -> str:
    return f"{NAME_PREFIX}{luks_uuid}"


def identify(device: Device, luks_path: str) -> StorageTarget:
    uuid = luks.luks_uuid(luks_path)
    registered = tables.registered_row(tables.read(luks.CRYPTTAB_PATH), luks_path, uuid)
    name = registered[0] if registered else own_name(uuid)
    ui.info(f"Name of the disk while it is open: {MAPPER_FOLDER}{name}")
    return StorageTarget(device, luks_path, uuid, name)


def select_storage_target() -> StorageTarget:
    device = device_module.select_device()
    for path in (device.path, device.partition(1)):
        if luks.is_luks(path):
            return identify(device, path)
    raise LimError(
        f"{device.path} holds no encrypted volume, neither on the whole disk nor on its first "
        "partition."
    )


def refuse_encrypted(device: Device) -> None:
    device_module.refuse_in_use(device)
    for path in runner.output(["lsblk", "-nrpo", "NAME", device.path]).split():
        if luks.is_luks(path):
            raise LimError(
                f"{path} already holds an encrypted volume (LUKS UUID {luks.luks_uuid(path)}). "
                f'Open it with "lim --type mount". To give up everything on '
                f'it, run "wipefs --all {path}" first.'
            )


def open_name(luks_path: str) -> str | None:
    tree = runner.output(["lsblk", "-nrpo", "NAME,TYPE", luks_path])
    for line in tree.splitlines():
        name, kind = line.split()
        if kind == "crypt":
            return Path(name).name
    return None


def luks_below(mapper_path: str) -> tuple[str, str]:
    tree = runner.output(["lsblk", "-nrpso", "NAME,TYPE", mapper_path])
    names, kinds = zip(*(line.split() for line in tree.splitlines()), strict=True)
    luks_path = names[kinds.index("crypt") + 1]
    return luks_path, luks.luks_uuid(luks_path)


def is_mount_point(path: str) -> bool:
    return runner.succeeds(["mountpoint", "-q", path])


def unmount(path: str) -> None:
    if is_mount_point(path):
        runner.run(["umount", path], sudo=True)


def _locked(name: str, mapper_path: str) -> bool:
    volume_group.close(mapper_path)
    closed = runner.run(["cryptsetup", "luksClose", name], sudo=True, check=False)
    return closed.returncode == 0


def close_mapping(name: str) -> None:
    if not runner.succeeds(["cryptsetup", "status", name], sudo=True):
        return
    mapper_path = f"{MAPPER_FOLDER}{name}"
    if _locked(name, mapper_path):
        return
    linux_started_a_group_meanwhile = bool(volume_group.layers_above(mapper_path))
    if not linux_started_a_group_meanwhile or not _locked(name, mapper_path):
        raise LimError(
            f"{mapper_path} stays open, because something still uses it. Unmount what lies on "
            'it and end what uses it, then run "lim --type umount". Do not unplug it before.'
        )


def close_on_undo(name: str, undo: Undo) -> None:
    undo.add(
        partial(close_mapping, name),
        f'{MAPPER_FOLDER}{name} is open; "cryptsetup close {name}" locks it once nothing uses it',
    )


def _name_in_the_way(target: StorageTarget) -> str | None:
    uuid = f"-{target.uuid.replace('-', '')}-"
    for mapping in device_module.SYS_BLOCK_PATH.glob("dm-*/dm"):
        if uuid in (mapping / "uuid").read_text():
            return (mapping / "name").read_text().strip()
    if runner.succeeds(["cryptsetup", "status", target.mapper_name], sudo=True):
        return target.mapper_name
    return None


def _refuse_name_in_use(target: StorageTarget) -> None:
    name = _name_in_the_way(target)
    if name is None:
        return
    status = runner.output(["cryptsetup", "status", name], sudo=True)
    backing = re.search(r"^\s*device:\s+(/\S+)$", status, re.MULTILINE)
    if backing and luks.is_luks(backing[1]) and luks.luks_uuid(backing[1]) == target.uuid:
        raise LimError(
            f"{target.device.path} is a copy of {backing[1]}, which is open as "
            f"{MAPPER_FOLDER}{name}. Use one of the two at a time."
        )
    disk = backing[1] if backing else "a disk that is no longer plugged in"
    raise LimError(
        f"{MAPPER_FOLDER}{name} is still open for {disk}. Unmount it and run "
        f'"cryptsetup close {name}", then start again.'
    )


def _open(target: StorageTarget, undo: Undo, key_file: list[str], secret: str | None) -> str:
    name = open_name(target.luks_path)
    if name:
        ui.info(f"{target.luks_path} is already open as {name}.")
        return f"{MAPPER_FOLDER}{name}"
    _refuse_name_in_use(target)
    asks = not key_file and not secret
    how = "; cryptsetup asks for its passphrase now" if asks else ""
    ui.info(f"Unlocking {target.luks_path}{how}...")
    close_on_undo(target.mapper_name, undo)
    runner.run(
        ["cryptsetup", "luksOpen", target.luks_path, target.mapper_name, *key_file],
        input_text=secret and f"{secret}\n",
        sudo=True,
        error_msg=" ".join(
            [f"{target.luks_path} was not unlocked.", *([luks.NO_KEY_FOUND] if asks else [])]
        ),
    )
    return target.mapper_path


def open_mapping(target: StorageTarget, undo: Undo, key: Path | None) -> str:
    return _open(target, undo, [f"--key-file={key}"] if key else [], None)


def open_new_mapping(target: StorageTarget, undo: Undo, passphrase: str) -> str:
    return _open(target, undo, [], passphrase)


def run_fdisk(disk_path: str, answers: str, flags: list[str]) -> None:
    runner.run(["fdisk", *flags, disk_path], input_text=answers, sudo=True)
    if shutil.which("udevadm"):
        runner.run(["udevadm", "settle", f"--timeout={UDEV_SECONDS}"], sudo=True, check=False)


def _clear_staging(volume: Path) -> None:
    unmount(str(volume))
    for folder in (volume, volume.parent):
        if folder.is_dir():
            folder.rmdir()


def _staging_volume(undo: Undo) -> Path:
    with system.finish_first():
        staging = Path(tempfile.mkdtemp(prefix="lim-mount-"))
        volume = staging / "volume"
        undo.add(
            partial(_clear_staging, volume),
            f'{staging}; remove it with "umount {volume}; rmdir {volume} {staging}"',
        )
    volume.mkdir()
    return volume


def restrict_volume_root(mapper_path: str, undo: Undo) -> None:
    user = system.real_user()
    ui.info(f"Giving the new file system to {user}...")
    volume = _staging_volume(undo)
    runner.run(["mount", mapper_path, str(volume)], sudo=True)
    runner.run(["chown", f"{user}:{user}", str(volume)], sudo=True)
    runner.run(["chmod", "0700", str(volume)], sudo=True)
    _clear_staging(volume)


def remove_new_folder(folder: Path, undo: Undo) -> None:
    def remove() -> None:
        if folder.is_dir():
            folder.rmdir()

    if not folder.is_dir():
        undo.add(remove, f"the empty folder {folder}")


def make_mount_folder(mount_path: str, undo: Undo) -> None:
    folder = Path(mount_path)
    if folder.is_dir():
        return
    ui.info(f"Creating the folder {mount_path}...")
    for new in (*reversed(folder.parents), folder):
        remove_new_folder(new, undo)
    runner.run(["mkdir", "-p", mount_path], sudo=True)


def mount_volume(mapper_path: str, mount_path: str, options: list[str], undo: Undo) -> None:
    make_mount_folder(mount_path, undo)
    if is_mount_point(mount_path):
        raise LimError(f"Another volume is mounted on {mount_path}; unmount that first.")
    ui.info(f"Mounting on {mount_path}...")
    undo.add(
        lambda: unmount(mount_path),
        f'{mount_path} is mounted; unmount it with "{shlex.join(["umount", mount_path])}"',
    )
    flags = ["-o", ",".join(options)] if options else []
    runner.run(["mount", *flags, mapper_path, mount_path], sudo=True)
