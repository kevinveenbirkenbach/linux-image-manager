import shlex
from dataclasses import replace
from functools import partial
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

NOT_BY_ITSELF, WHEN_IT_IS_USED = "noauto", "x-systemd.automount"


def _in_crypttab(key: Path) -> bool:
    rows = tables.rows(tables.read(luks.CRYPTTAB_PATH))
    return any(row[2:3] == [str(key)] for row in rows)


def _drop_new_key(target: StorageTarget, key: Path, secret: str, *, named_before: bool) -> None:
    if _in_crypttab(key) and not named_before:
        raise LimError(f"{luks.CRYPTTAB_PATH} still names it")
    luks.drop_key(target.luks_path, target.uuid, key, secret)


def _ensure_key(target: StorageTarget, undo: Undo) -> Path:
    key = crypttab.key_path(target)
    if not key.exists():
        remove_new_folder(key.parent, undo)
        secret = luks.new_secret()
        disk = f"UUID={target.uuid}"
        remove_slot = shlex.join(["cryptsetup", "luksRemoveKey", disk, str(key)])
        undo.add(
            partial(_drop_new_key, target, key, secret, named_before=_in_crypttab(key)),
            f"the key file {key} and its key slot; remove both with "
            f'"{remove_slot} && {shlex.join(["rm", str(key)])}"',
        )
        luks.add_key(target.luks_path, key, secret)
    elif not luks.opens_with(target.luks_path, key):
        crypttab.refuse_wrong_key(target, key)
    else:
        ui.info(f"The key file {key} already opens {target.luks_path}.")
    return key


def _crypttab(text: str, keys: dict[StorageTarget, Path]) -> str:
    for target, key in keys.items():
        row = tables.registered_row(text, target.luks_path, target.uuid)
        if row:
            text = tables.upgraded(text, row, row, tables.SURVIVES_CRYPTTAB, tables.LINE_END)
        else:
            line = f"{target.mapper_name} UUID={target.uuid} {key} luks,{tables.SURVIVES_CRYPTTAB}"
            text = tables.appended(text, line)
    return text


def _fstab(text: str, volume: Filesystem, mount_path: str) -> str:
    sources = volume.sources()
    registered = tables.fstab_rows(text, sources)
    for row in registered:
        source = sources[0] if volume.total > 1 else row[0]
        text = tables.upgraded(
            text, row, [source, *row[1:]], tables.SURVIVES_FSTAB, tables.LINE_FEED
        )
    if registered:
        return text
    return tables.appended(
        text, f"{sources[0]} {mount_path} {volume.kind} defaults,{tables.SURVIVES_FSTAB} 0 2"
    )


def _name_lines_that_stop_the_boot() -> None:
    readers = {luks.CRYPTTAB_PATH: tables.rows, luks.FSTAB_PATH: tables.fstab_lines}
    for path, lines_of in readers.items():
        for row in lines_of(tables.read(path)):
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
    crypttab.refuse_formatting(keys)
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


def _with_the_line_of_a_lost_disk(volume: Filesystem, targets: list[StorageTarget]) -> Filesystem:
    if volume.total == 1 or volume.in_fstab():
        return volume
    lost = crypttab.lost_partner(tables.read(luks.CRYPTTAB_PATH), targets)
    if lost is None:
        return volume
    lost_mapper = f"{MAPPER_FOLDER}{lost[0]}"
    lines = tables.fstab_rows(tables.read(luks.FSTAB_PATH), [lost_mapper])
    if not lines or any(row[2:3] not in ([volume.kind], ["auto"]) for row in lines):
        return volume
    folders = " and ".join(tables.unescaped(row[1]) for row in lines)
    ui.info(
        f"{luks.FSTAB_PATH} mounts {lost_mapper} on {folders}, but its disk, "
        f"{tables.crypttab_source(lost)}, is not plugged in. An older lim named a RAID1 after its "
        "first disk. After a no, this line stays and the RAID1 gets a folder of its own."
    )
    ours = ui.confirm("Is it the lost disk of this RAID1, so that the RAID1 takes over its folder?")
    return replace(volume, tags=(*volume.tags, lost_mapper)) if ours else volume


def _refuse_a_line_by_label(volume: Filesystem) -> None:
    unclear = volume.named_only_by_label()
    if unclear:
        raise LimError(unclear)


def _name_another_folder(volume: Filesystem) -> None:
    mounted = volume.mount_points
    if mounted and volume.mount_path() not in mounted:
        ui.warning(f"Mounted on {mounted[0]} now, on {volume.mount_path()} after the restart.")


def _mounts_by_itself(row: list[str]) -> bool:
    options = tables.options(row)
    return NOT_BY_ITSELF not in options or WHEN_IT_IS_USED in options


def _tell_what_the_next_start_does(name: str, keys: dict, volume: Filesystem) -> None:
    crypttab, fstab = tables.read(luks.CRYPTTAB_PATH), tables.read(luks.FSTAB_PATH)
    opened = [tables.registered_row(crypttab, target.luks_path, target.uuid) for target in keys]
    waits = any(NOT_BY_ITSELF in tables.options(row) for row in opened if row)
    mounts = [
        row
        for row in tables.fstab_rows(fstab, volume.sources())
        if _mounts_by_itself(row) and (not waits or row[0].startswith(MAPPER_FOLDER))
    ]
    if mounts:
        ui.success(f"This machine opens and mounts {name} by itself from its next start on.")
    else:
        ui.success(
            f"Registered {name}. A line of it says {NOT_BY_ITSELF}, so this machine does not mount "
            "it by itself."
        )


def register(targets: list[StorageTarget], name: str) -> None:
    crypttab.refuse_formatting(targets)
    with undone_on_failure() as undo:
        keys = {target: _ensure_key(target, undo) for target in targets}
        volume = _volume_of(keys, undo)
        _refuse_a_line_by_label(volume)
        volume = _with_the_line_of_a_lost_disk(volume, targets)
        _name_another_folder(volume)
        mount_path = volume.mount_path()
        make_mount_folder(mount_path, undo)
        tables.change(luks.CRYPTTAB_PATH, lambda text: _crypttab(text, keys), undo)
        tables.change(luks.FSTAB_PATH, lambda text: _fstab(text, volume, mount_path), undo)
    _name_lines_that_stop_the_boot()
    _tell_what_the_next_start_does(name, keys, volume)
