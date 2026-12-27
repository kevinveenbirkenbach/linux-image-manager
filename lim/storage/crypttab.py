import os
import shlex
from collections.abc import Iterable
from itertools import pairwise
from pathlib import Path
from typing import NoReturn

from lim.core import luks, runner
from lim.core.errors import LimError
from lim.storage import tables
from lim.storage.common import (
    MAPPER_FOLDER,
    NAME_PREFIX,
    StorageTarget,
    own_name,
)

ELSEWHERE = "If it belongs to another disk, write the UUID or PARTUUID of that disk there."
KEY_FROM_ELSEWHERE = {
    "fido2-device",
    "header",
    "key-slot",
    "keyfile-erase",
    "keyfile-offset",
    "keyfile-size",
    "pkcs11-uri",
    "tpm2-device",
}


def _refuse(target: StorageTarget, lines: list[list[str]], remedy: str) -> NoReturn:
    intro = f"{luks.CRYPTTAB_PATH} names {target.luks_path} in a way lim does not register."
    raise LimError("\n".join([f"{intro} {remedy}", *(" ".join(line) for line in lines)]))


def _named(options: set[str], row: list[str]) -> str:
    return ", ".join(sorted(options & tables.option_names(row)))


def _refuse_what_destroys(target: StorageTarget, row: list[str]) -> None:
    found = _named(tables.CAN_DESTROY_DATA, row)
    if found:
        remedy = (
            f"With {found}, the start can destroy what is on the disk. {ELSEWHERE} "
            f"Otherwise remove it, here and in {luks.FSTAB_PATH}."
        )
        _refuse(target, [row], remedy)


def _refuse_other_keys(target: StorageTarget, row: list[str]) -> None:
    found = _named(KEY_FROM_ELSEWHERE, row)
    if found:
        remedy = (
            f"lim does not handle {found}. {ELSEWHERE} If it is the line of this disk, add "
            f'"{tables.SURVIVES_CRYPTTAB}" to it and "{tables.SURVIVES_FSTAB}" to its line in '
            f"{luks.FSTAB_PATH} yourself, so that a missing disk does not stop the start."
        )
        _refuse(target, [row], remedy)


def _only_line(target: StorageTarget, lines: list[list[str]]) -> list[str]:
    by_uuid = f"UUID={target.uuid}"
    for line in lines:
        _refuse_what_destroys(target, line)
    if len(lines) > 1:
        remedy = (
            f"Keep one of these lines, the one whose name {luks.FSTAB_PATH} uses, with {by_uuid} "
            "as its second field. Remove the others there and here. If one belongs to another "
            "disk, keep it and write the UUID or PARTUUID of that disk into it."
        )
        _refuse(target, lines, remedy)
    row = lines[0]
    _refuse_other_keys(target, row)
    if row[1] != by_uuid:
        own = f"If this line belongs to that disk, write {by_uuid} as its second field."
        _refuse(target, lines, f"{own} {ELSEWHERE}")
    return row


def _keeps_its_key(row: list[str], others: list[list[str]], own_key: Path) -> bool:
    key = Path("".join(row[2:3]))
    usable = key.parent == luks.LUKS_KEY_DIRECTORY or key.is_file()
    return key == own_key or (usable and row[2:3] not in [other[2:3] for other in others])


def opened_by_its_key(row: list[str] | None, luks_path: str) -> bool:
    key = Path("".join((row or [])[2:3]))
    try:
        return key.is_absolute() and key.is_file() and luks.opens_with(luks_path, key)
    except (LimError, OSError):
        return False


def _links_after_the_start(target: StorageTarget) -> list[str]:
    name, uuid = target.mapper_name, target.uuid.replace("-", "")
    by_uuid = [f"dm-uuid-CRYPT-LUKS{version}-{uuid}-{name}" for version in (1, 2)]
    return [f"{tables.DISK_LINKS}/by-id/{link}" for link in (f"dm-name-{name}", *by_uuid)]


def _devices_of(target: StorageTarget) -> set[str]:
    below, above = (
        runner.output(["lsblk", flags, "NAME,TYPE", target.luks_path])
        for flags in ("-nrpso", "-nrpo")
    )
    lines = [*below.splitlines(), *above.splitlines()]
    layers = [line.split()[0] for line in lines]
    own = [target.luks_path, target.mapper_path]
    paths = [*own, *_links_after_the_start(target), *layers]
    return {os.path.realpath(path) for path in paths}


def _names_a_layer(row: list[str], target: StorageTarget, devices: set[str]) -> bool:
    source = tables.crypttab_source(row)
    return source == f"UUID={target.uuid}" or tables.named_device(source) in devices


def refuse_formatting(targets: Iterable[StorageTarget]) -> None:
    rows = tables.rows(tables.read(luks.CRYPTTAB_PATH))
    for target in targets:
        devices = _devices_of(target)
        for row in rows:
            if _names_a_layer(row, target, devices):
                _refuse_what_destroys(target, row)


def key_path(target: StorageTarget) -> Path:
    text = tables.read(luks.CRYPTTAB_PATH)
    own_key = luks.LUKS_KEY_DIRECTORY / f"{own_name(target.uuid)}.keyfile"
    lines = tables.crypttab_rows(text, target.luks_path, target.uuid)
    if not lines:
        return own_key
    row = _only_line(target, lines)
    others = [other for other in tables.rows(text) if other != row]
    if row[0] in [other[0] for other in others]:
        remedy = "An older lim gave its name to two disks. Remove this line and start again:"
        _refuse(target, [row], remedy)
    if not _keeps_its_key(row, others, own_key):
        remedy = f"It needs a key file of its own: write {own_key} as the third field, start again."
        _refuse(target, [row], remedy)
    return Path(row[2])


def refuse_wrong_key(target: StorageTarget, key: Path) -> NoReturn:
    old = f"{key}.old"
    move = shlex.join(["mv", "--backup=numbered", str(key), old])
    sharing = [
        f"This line needs the file too, so write {old} as the third field there: {' '.join(row)}"
        for row in tables.rows(tables.read(luks.CRYPTTAB_PATH))
        if row[2:3] == [str(key)] and row[1] != f"UUID={target.uuid}"
    ]
    refusal = (
        f"The key file {key} does not open {target.luks_path}: a restored backup or a "
        f"cancelled run. lim never overwrites a key file; move it away and start again: {move}"
    )
    raise LimError("\n".join([refusal, *sharing]))


def _from_an_older_lim(row: list[str]) -> bool:
    source = tables.crypttab_source(row)
    is_own_name = row[0] == own_name(source.removeprefix("UUID="))
    return row[0].startswith(NAME_PREFIX) and source.startswith("UUID=") and not is_own_name


def _is_gone(row: list[str]) -> bool:
    device = tables.named_device(tables.crypttab_source(row))
    return not any(Path(path).exists() for path in (MAPPER_FOLDER + row[0], device))


def _is_lost(row: list[str], names: list[str]) -> bool:
    return _from_an_older_lim(row) and names.count(row[0]) == 1 and _is_gone(row)


def _only_old_row(text: str, targets: Iterable[StorageTarget]) -> list[str] | None:
    chosen = [tables.registered_row(text, target.luks_path, target.uuid) for target in targets]
    old = [row for row in chosen if row and _from_an_older_lim(row)]
    return old[0] if len(old) == 1 else None


def lost_partner(text: str, targets: Iterable[StorageTarget]) -> list[str] | None:
    rows = tables.rows(text)
    names = [row[0] for row in rows]
    left = _only_old_row(text, targets)
    lost = (first for first, second in pairwise(rows) if second == left and _is_lost(first, names))
    return next(lost, None)
