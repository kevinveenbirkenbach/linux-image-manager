import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from lim.core.errors import LimError
from lim.image.security.tamper.settings import under

PENDING_DIR = Path("/etc/lim/pending")
CURRENT = "current"
VERSION = 1
NAME_PATTERN = re.compile(r"transaction-[A-Za-z0-9_]+\.json")
PACKAGE_KEYS = ("name", "version", "archive", "sha256")
RECORD_KEYS = ("version", "takes_over", "packages")


@dataclass(frozen=True)
class Package:
    name: str
    version: str
    archive: str
    sha256: str


@dataclass(frozen=True)
class Record:
    name: str
    takes_over: bool
    packages: tuple[Package, ...]


def pending_dir(root: Path) -> Path:
    return under(root, PENDING_DIR)


def _check_name(name: str, source: Path) -> str:
    if not NAME_PATTERN.fullmatch(name):
        raise LimError(f"{source} names {name!r}, which is no pending record name.")
    return name


def _write_atomic(path: Path, text: str) -> None:
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
        Path(temporary).replace(path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def create(root: Path, packages: tuple[Package, ...], *, takes_over: bool) -> Record:
    directory = pending_dir(root)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle, path = tempfile.mkstemp(dir=directory, prefix="transaction-", suffix=".json")
    data = {
        "version": VERSION,
        "takes_over": takes_over,
        "packages": [asdict(package) for package in packages],
    }
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2)
    name = Path(path).name
    _write_atomic(directory / CURRENT, name + "\n")
    return Record(name, takes_over, packages)


def _package(data: object, source: Path) -> Package:
    if not isinstance(data, dict) or sorted(data) != sorted(PACKAGE_KEYS):
        raise LimError(f"{source} holds a package entry without exactly {PACKAGE_KEYS}.")
    return Package(**{key: str(data[key]) for key in PACKAGE_KEYS})


def load(root: Path, name: str) -> Record:
    path = pending_dir(root) / _check_name(name, pending_dir(root))
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise LimError(f"Pending record {path} is no readable JSON: {exc}") from exc
    if not isinstance(data, dict) or sorted(data) != sorted(RECORD_KEYS):
        raise LimError(f"Pending record {path} holds not exactly the keys {RECORD_KEYS}.")
    if data["version"] != VERSION:
        raise LimError(f"Pending record {path} has version {data['version']!r}.")
    packages = tuple(_package(entry, path) for entry in data["packages"])
    return Record(name, data["takes_over"] is True, packages)


def current_name(root: Path) -> str | None:
    pointer = pending_dir(root) / CURRENT
    if not pointer.is_file():
        return None
    return _check_name(pointer.read_text(encoding="utf-8").strip(), pointer)


def names(root: Path) -> tuple[str, ...]:
    directory = pending_dir(root)
    if not directory.is_dir():
        return ()
    return tuple(
        sorted(path.name for path in directory.iterdir() if NAME_PATTERN.fullmatch(path.name))
    )


def every(root: Path) -> tuple[Record, ...]:
    return tuple(load(root, name) for name in names(root))


def left_behind(root: Path) -> tuple[Record, ...]:
    own = current_name(root)
    return tuple(load(root, name) for name in names(root) if name != own)


def delete(root: Path, name: str) -> None:
    (pending_dir(root) / _check_name(name, pending_dir(root))).unlink(missing_ok=True)


def finish(root: Path, name: str) -> None:
    delete(root, name)
    (pending_dir(root) / CURRENT).unlink(missing_ok=True)
