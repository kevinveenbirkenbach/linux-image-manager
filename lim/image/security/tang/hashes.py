import hashlib
import os
import re
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from lim.core.errors import LimError

HASH_FILE = Path("/etc/lim/boot-files.sha256")
CHUNK_BYTES = 1 << 20
LINE_PATTERN = re.compile(r"^([0-9a-f]{64})  (.+)$")
CMDLINE = "cmdline.txt"
FIRSTBOOT_ARGUMENT = re.compile(rb" init=/usr/lib/raspberrypi-sys-mods/firstboot(?=\s|$)")
EXCLUDED = {
    "grubenv": "GRUB rewrites its environment block at every boot (saved entry, boot counter).",
    "loader/random-seed": "systemd-boot refreshes the random seed at every boot.",
}


@dataclass(frozen=True)
class Difference:
    changed: tuple[str, ...]
    added: tuple[str, ...]
    removed: tuple[str, ...]

    def empty(self) -> bool:
        return not (self.changed or self.added or self.removed)


def named(relative: str, names: Iterable[str]) -> bool:
    return any(relative == name or relative.endswith("/" + name) for name in names)


def is_excluded(relative: str) -> bool:
    return named(relative, EXCLUDED)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _check_name(relative: str) -> None:
    if "\n" in relative or "\\" in relative:
        raise LimError(f"boot file name {relative!r} holds a newline or backslash; refusing.")


def _refuse_symlink(path: Path) -> None:
    if path.is_symlink():
        raise LimError(f"boot file {path} is a symbolic link; refusing to hash around it.")


def _relative_files(boot_dir: Path) -> list[str]:
    found = []
    for root, directories, names in os.walk(boot_dir):
        for directory in directories:
            _refuse_symlink(Path(root) / directory)
        for name in names:
            path = Path(root) / name
            _refuse_symlink(path)
            relative = path.relative_to(boot_dir).as_posix()
            _check_name(relative)
            found.append(relative)
    return sorted(found)


def _hash_boot_file(boot_dir: Path, relative: str) -> str:
    if not named(relative, (CMDLINE,)):
        return sha256_file(boot_dir / relative)
    text = FIRSTBOOT_ARGUMENT.sub(b"", (boot_dir / relative).read_bytes())
    return hashlib.sha256(text).hexdigest()


def hash_boot_dir(boot_dir: Path) -> dict[str, str]:
    return {
        relative: _hash_boot_file(boot_dir, relative)
        for relative in _relative_files(boot_dir)
        if not is_excluded(relative)
    }


def render(hashes: dict[str, str]) -> str:
    return "".join(f"{hashes[path]}  {path}\n" for path in sorted(hashes))


def write(target: Path, hashes: dict[str, str]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=target.name + ".")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(render(hashes))
        Path(temporary).chmod(0o644)
        Path(temporary).replace(target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def parse(text: str, source: Path) -> dict[str, str]:
    hashes = {}
    for number, line in enumerate(text.splitlines(), start=1):
        match = LINE_PATTERN.match(line)
        if match is None:
            raise LimError(f"{source} line {number} is not a sha256sum line.")
        digest, relative = match.groups()
        if relative in hashes:
            raise LimError(f"{source} line {number} repeats the path {relative}.")
        hashes[relative] = digest
    return hashes


def read(source: Path) -> dict[str, str]:
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise LimError(f"{source} is not readable: {exc}") from exc
    return parse(text, source)


def compare(stored: dict[str, str], current: dict[str, str]) -> Difference:
    shared = stored.keys() & current.keys()
    return Difference(
        changed=tuple(sorted(path for path in shared if stored[path] != current[path])),
        added=tuple(sorted(current.keys() - stored.keys())),
        removed=tuple(sorted(stored.keys() - current.keys())),
    )
