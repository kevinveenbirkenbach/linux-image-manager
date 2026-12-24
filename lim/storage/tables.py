import os
import re
import tempfile
from collections.abc import Callable
from pathlib import Path

from lim.core import system, ui
from lim.core.errors import LimError
from lim.storage.undo import Undo

DISK_LINKS = Path("/dev/disk")
OPTIONS = 3
SURVIVES_CRYPTTAB = "nofail"
SURVIVES_FSTAB = "nofail,x-systemd.before=local-fs.target,x-systemd.device-timeout=90s"
NEW_TABLE_MODE = 0o600
ORDER = "x-systemd.before"
ONLY_FOR_THE_START = {"defaults", "auto", "noauto", "nofail"}


def rows(text: str) -> list[list[str]]:
    return [
        line.split()
        for line in text.split("\n")
        if line.strip() and not line.lstrip().startswith("#")
    ]


def read(path: Path) -> str:
    if not path.exists():
        return ""
    with path.open(errors="surrogateescape", newline="") as handle:
        return handle.read()


def crypttab_row(text: str, uuid: str) -> list[str] | None:
    return next((row for row in rows(text) if row[1:2] == [f"UUID={uuid}"]), None)


def crypttab_source(row: list[str]) -> str:
    return re.sub("[\"']", "", "".join(row[1:2]))


def named_device(source: str) -> str:
    tag, _, value = source.partition("=")
    if value and not source.startswith("/"):
        source = str(DISK_LINKS / f"by-{tag.lower()}" / value)
    return os.path.realpath(source)


def fstab_rows(text: str, sources: list[str]) -> list[list[str]]:
    return [row for row in rows(text) if row[0] in sources]


def options(row: list[str]) -> list[str]:
    return "".join(row[OPTIONS : OPTIONS + 1]).split(",")


def stops_the_boot(row: list[str]) -> bool:
    return not {"nofail", "noauto"} & set(options(row))


def unescaped(field: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), field)


def mount_options(row: list[str]) -> list[str]:
    return [
        option
        for option in unescaped(",".join(options(row))).split(",")
        if option and option not in ONLY_FOR_THE_START and not option.startswith("x-")
    ]


def _has(present: list[str], option: str) -> bool:
    key = option.partition("=")[0]
    if key == ORDER:
        return option in present
    return key in [other.partition("=")[0] for other in present]


def _surviving(fields: list[str], options: str) -> list[str]:
    if len(fields) <= OPTIONS:
        return [*fields, options]
    present = fields[OPTIONS].split(",")
    if "noauto" in present:
        return fields
    missing = [option for option in options.split(",") if not _has(present, option)]
    return [*fields[:OPTIONS], ",".join([*present, *missing]), *fields[OPTIONS + 1 :]]


def upgraded(text: str, row: list[str], wanted: list[str], options: str) -> str:
    fields = _surviving(wanted, options)
    if fields == row:
        return text
    ui.info(f"Changing the line : {' '.join(row)}")
    ui.info(f"to                : {' '.join(fields)}")
    lines = text.split("\n")
    return "\n".join(
        " ".join(fields) + "\r" * line.endswith("\r") if line.split() == row else line
        for line in lines
    )


def appended(text: str, line: str) -> str:
    ui.info(f"Adding the line   : {line}")
    separator = "" if not text or text.endswith("\n") else "\n"
    return f"{text}{separator}{line}\n"


@system.finish_first()
def _write(path: Path, text: str) -> None:
    target = path.resolve()
    descriptor, copy = tempfile.mkstemp(dir=target.parent, prefix=".lim-")
    try:
        with os.fdopen(descriptor, "w", errors="surrogateescape", newline="") as handle:
            handle.write(text)
            if target.exists():
                status = target.stat()
                os.fchown(handle.fileno(), status.st_uid, status.st_gid)
                os.fchmod(handle.fileno(), status.st_mode & 0o7777)
            else:
                os.fchmod(handle.fileno(), NEW_TABLE_MODE)
            handle.flush()
            os.fsync(handle.fileno())
        Path(copy).replace(target)
    except BaseException:
        Path(copy).unlink(missing_ok=True)
        raise


def change(path: Path, edit: Callable[[str], str], undo: Undo) -> None:
    existed = path.exists()
    before = read(path)
    after = edit(before)
    if after == before:
        ui.info(f"{path} already holds what this disk needs.")
        return

    def restore() -> None:
        now = read(path)
        if now == before:
            return
        if now != after:
            raise LimError(f"{path} was changed by somebody else meanwhile")
        if existed:
            _write(path, before)
        else:
            path.unlink()

    undo.add(restore, f"the new lines in {path}")
    _write(path, after)
