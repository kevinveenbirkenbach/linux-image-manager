import shlex
from dataclasses import replace
from pathlib import Path

from lim.core import luks, ui
from lim.core.errors import LimError
from lim.storage import crypttab, filesystem, tables
from lim.storage.common import (
    MAPPER_FOLDER,
    NAME_PREFIX,
    StorageTarget,
    close_mapping,
    make_mount_folder,
    open_mapping,
    open_name,
    remove_new_folder,
)
from lim.storage.filesystem import Filesystem
from lim.storage.undo import Undo, undone_on_failure


def _ensure_key(target: StorageTarget, undo: Undo) -> Path:
    key = crypttab.key_path(target)
    if not key.exists():
        remove_new_folder(key.parent, undo)
        remove_slot = shlex.join(["cryptsetup", "luksRemoveKey", target.luks_path, str(key)])
        undo.add(
            lambda: luks.drop_key(target.luks_path, key),
            f"the key file {key} and its key slot; remove both with "
            f'"{remove_slot} && {shlex.join(["rm", str(key)])}"',
        )
        luks.add_key(target.luks_path, key)
    elif not luks.opens_with(target.luks_path, key):
        crypttab.refuse_wrong_key(target, key)
    else:
        ui.info(f"The key file {key} already opens {target.luks_path}.")
    return key


def _crypttab(text: str, keys: dict[StorageTarget, Path]) -> str:
    for target, key in keys.items():
        row = tables.crypttab_row(text, target.uuid)
        if row:
            text = tables.upgraded(text, row, row, tables.SURVIVES_CRYPTTAB)
        else:
            line = f"{target.mapper_name} UUID={target.uuid} {key} luks,{tables.SURVIVES_CRYPTTAB}"
            text = tables.appended(text, line)
    return text


def _fstab(text: str, volume: Filesystem, mount_path: str) -> str:
    sources = volume.sources()
    registered = tables.fstab_rows(text, sources)
    for row in registered:
        source = sources[0] if volume.total > 1 else row[0]
        text = tables.upgraded(text, row, [source, *row[1:]], tables.SURVIVES_FSTAB)
    if registered:
        return text
    return tables.appended(
        text, f"{sources[0]} {mount_path} {volume.kind} defaults,{tables.SURVIVES_FSTAB} 0 2"
    )


def _name_lines_that_stop_the_boot() -> None:
    for path in (luks.CRYPTTAB_PATH, luks.FSTAB_PATH):
        for row in tables.rows(tables.read(path)):
            of_lim = row[0].removeprefix(MAPPER_FOLDER).startswith(NAME_PREFIX)
            if of_lim and tables.stops_the_boot(row):
                ui.warning(
                    f"Without its disk, this line in {path} still stops the start. Register that "
                    f"disk again, or remove the line if the disk is gone: {' '.join(row)}"
                )


def _volume_of(keys: dict[StorageTarget, Path], undo: Undo) -> Filesystem:
    closed = [target for target in keys if open_name(target.luks_path) is None]
    mapper_paths = [open_mapping(target, undo, key) for target, key in keys.items()]
    volumes = [filesystem.to_mount(mapper_path) for mapper_path in mapper_paths]
    volume = volumes[0]
    if not volume.complete or set(mapper_paths) != set(volume.paths):
        chosen = ", ".join(target.device.path for target in keys)
        raise LimError(
            f"The volume on {chosen} has {volume.total} disk(s). Use "
            '"lim --type single-boot" for one disk and "lim --type raid1-boot" for the two disks '
            "of a RAID1."
        )
    for target in closed:
        close_mapping(target.mapper_name)
    return replace(volume, paths=tuple(target.mapper_path for target in keys))


def _name_another_folder(volume: Filesystem) -> None:
    mounted = volume.mount_points
    if mounted and volume.mount_path() not in mounted:
        ui.warning(f"Mounted on {mounted[0]} now, on {volume.mount_path()} after the restart.")


def register(targets: list[StorageTarget]) -> None:
    with undone_on_failure() as undo:
        keys = {target: _ensure_key(target, undo) for target in targets}
        volume = _volume_of(keys, undo)
        _name_another_folder(volume)
        mount_path = volume.mount_path()
        make_mount_folder(mount_path, undo)
        tables.change(luks.CRYPTTAB_PATH, lambda text: _crypttab(text, keys), undo)
        tables.change(luks.FSTAB_PATH, lambda text: _fstab(text, volume, mount_path), undo)
    _name_lines_that_stop_the_boot()
