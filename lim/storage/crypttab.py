import os
import shlex
from pathlib import Path
from typing import NoReturn

from lim.core import luks
from lim.core.errors import LimError
from lim.storage import tables
from lim.storage.common import NAME_PREFIX, StorageTarget

ELSEWHERE = "If it belongs to another disk, write the UUID or PARTUUID of that disk there."
CAN_DESTROY_DATA = {"plain", "swap", "tmp"}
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
    return ", ".join(sorted(options & {name.partition("=")[0] for name in tables.options(row)}))


def _refuse_what_destroys(target: StorageTarget, row: list[str]) -> None:
    found = _named(CAN_DESTROY_DATA, row)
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


def _names(target: StorageTarget, source: str) -> bool:
    if source.startswith("UUID="):
        return source == f"UUID={target.uuid}"
    return tables.named_device(source) == os.path.realpath(target.luks_path)


def _lines_of(target: StorageTarget, rows: list[list[str]]) -> list[list[str]]:
    return [row for row in rows if _names(target, tables.crypttab_source(row))]


def _keeps_its_key(row: list[str], others: list[list[str]], own_key: Path) -> bool:
    key = Path("".join(row[2:3]))
    usable = key.parent == luks.LUKS_KEY_DIRECTORY or key.is_file()
    return key == own_key or (usable and row[2:3] not in [other[2:3] for other in others])


def key_path(target: StorageTarget) -> Path:
    rows = tables.rows(tables.read(luks.CRYPTTAB_PATH))
    own_key = luks.LUKS_KEY_DIRECTORY / f"{NAME_PREFIX}{target.uuid}.keyfile"
    lines = _lines_of(target, rows)
    if not lines:
        return own_key
    row = _only_line(target, lines)
    others = [other for other in rows if other != row]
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
