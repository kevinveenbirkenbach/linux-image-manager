import locale
import os
import re
import tempfile
from collections.abc import Callable
from pathlib import Path

from lim.core import system, ui
from lim.core.errors import LimError
from lim.storage.undo import Undo

DISK_LINKS = Path("/dev/disk")
LINE_END = re.compile(r"([\n\r\0])")
LINE_FEED = re.compile(r"(\r?\n)")
OPTIONS = 3
SURVIVES_CRYPTTAB = "nofail"
SURVIVES_FSTAB = "nofail,x-systemd.before=local-fs.target,x-systemd.device-timeout=90s"
NEW_TABLE_MODE = 0o600
ORDER = "x-systemd.before"
ONLY_FOR_THE_START = {"defaults", "auto", "noauto", "nofail"}
CAN_DESTROY_DATA = {"plain", "swap", "tmp"}
TEMP_PREFIX = ".lim-"


def _fields(line: str) -> list[str]:
    return re.findall(r"[^ \t\n\v\f\r\0]+", line)


def rows(text: str) -> list[list[str]]:
    found = [_fields(line) for line in LINE_END.split(text)]
    return [row for row in found if row and not row[0].startswith("#")]


def fstab_lines(text: str) -> list[list[str]]:
    return rows(re.sub(r"[\r\0]", " ", text))


def read(path: Path) -> str:
    if not path.exists():
        return ""
    with path.open(errors="surrogateescape", newline="") as handle:
        return handle.read()


def _unquoted(field: str) -> str:
    return re.sub(r"""^([^=]*=)?(["'])(.*)\2$""", r"\1\3", field)


def crypttab_source(row: list[str]) -> str:
    source = _unquoted("".join(row[1:2]))
    if not source.startswith("/"):
        return source
    path, folder = os.path.normpath(source), f"{DISK_LINKS}/by-uuid/"
    return f"UUID={path.removeprefix(folder)}" if path.startswith(folder) else path


def _escaped(match: re.Match[str]) -> str:
    return "".join(f"\\x{byte:02x}" for byte in match[0].encode(errors="surrogateescape"))


def _as_link_name(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_#+.:=@\x80-\ud7ff\ue000-\U0010ffff-]", _escaped, value)


def named_device(source: str) -> str:
    tag, _, value = source.partition("=")
    if value and not source.startswith("/"):
        source = str(DISK_LINKS / f"by-{tag.lower()}" / _as_link_name(value))
    return os.path.realpath(source)


def _names(source: str, luks_path: str, uuid: str) -> bool:
    if source.startswith("UUID="):
        return source == f"UUID={uuid}"
    return named_device(source) == os.path.realpath(luks_path)


def crypttab_rows(text: str, luks_path: str, uuid: str) -> list[list[str]]:
    return [row for row in rows(text) if _names(crypttab_source(row), luks_path, uuid)]


def _registers(row: list[str]) -> bool:
    links = (f"{DISK_LINKS}/by-id/", f"{DISK_LINKS}/by-partuuid/")
    lasting = crypttab_source(row).startswith(("UUID=", "PARTUUID=", *links))
    return lasting and not CAN_DESTROY_DATA & option_names(row)


def registered_row(text: str, luks_path: str, uuid: str) -> list[str] | None:
    found = filter(_registers, crypttab_rows(text, luks_path, uuid))
    return min(found, key=lambda row: crypttab_source(row) != f"UUID={uuid}", default=None)


def _fstab_source(row: list[str]) -> str:
    return unescaped(_unquoted(row[0]))


def fstab_rows(text: str, sources: list[str]) -> list[list[str]]:
    found = fstab_lines(text)
    return [row for source in sources for row in found if _fstab_source(row) == source]


def folders(text: str) -> set[str]:
    return {os.path.realpath(unescaped("".join(row[1:2]))) for row in fstab_lines(text)}


def label_of(row: list[str]) -> str:
    source = _fstab_source(row)
    folder = f"{DISK_LINKS}/by-label/"
    if source.startswith(folder):
        name = source.removeprefix(folder)
        return re.sub(r"\\x([0-9a-f]{2})", lambda match: chr(int(match[1], 16)), name)
    return source.removeprefix("LABEL=") if source.startswith("LABEL=") else ""


def options(row: list[str]) -> list[str]:
    return "".join(row[OPTIONS : OPTIONS + 1]).split(",")


def option_names(row: list[str]) -> set[str]:
    return {option.partition("=")[0] for option in options(row)}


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


def upgraded(
    text: str, row: list[str], wanted: list[str], options: str, ends: re.Pattern[str]
) -> str:
    fields = _surviving(wanted, options)
    if fields == row:
        return text
    ui.info(f"Changing the line : {' '.join(row)}")
    ui.info(f"to                : {' '.join(fields)}")
    return "".join(" ".join(fields) if _fields(line) == row else line for line in ends.split(text))


def appended(text: str, line: str) -> str:
    ui.info(f"Adding the line   : {line}")
    separator = "" if not text or text.endswith("\n") else "\n"
    return f"{text}{separator}{line}\n"


@system.finish_first()
def replace_file(path: Path, content: bytes) -> None:
    target = path.resolve()
    descriptor, copy = tempfile.mkstemp(dir=target.parent, prefix=TEMP_PREFIX)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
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


def write(path: Path, text: str) -> None:
    encoding = locale.getpreferredencoding(do_setlocale=False)
    replace_file(path, text.encode(encoding, "surrogateescape"))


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
            write(path, before)
        else:
            path.resolve().unlink()

    undo.add(restore, f"the new lines in {path}")
    write(path, after)
