import hashlib
import os
import re
import stat
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from lim.core.errors import LimError

HASH_FILE = Path("/etc/lim/boot-files.sha256")
CHUNK_BYTES = 1 << 20
MAX_PATHS_LENGTH = 1 << 18
MAX_BYTES = 1 << 32
LINE_PATTERN = re.compile(r"^([0-9a-f]{64})  (.+)$")
NOT_HASHED = "no readable regular file"
CMDLINE = "cmdline.txt"
FIRSTBOOT_ARGUMENT = re.compile(rb" init=/usr/lib/raspberrypi-sys-mods/firstboot(?=\s|$)")
EXCLUDED = {
    "grubenv": "GRUB rewrites its environment block at every boot (saved entry, boot counter).",
    "loader/random-seed": "systemd-boot refreshes the random seed at every boot.",
}
DELETED_AT_FIRST_BOOT = {
    "ssh": "Raspberry Pi OS deletes this marker once it has switched sshd on.",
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


def escaped(name: str) -> str:
    return "".join(
        char if char.isprintable() and char != "\\" else char.encode("unicode_escape").decode()
        for char in name
    )


def _entries(boot_dir: Path) -> list[Path]:
    found, folders, length = [], [boot_dir], 0
    while folders:
        folder, names = folders.pop(), set()
        try:
            with os.scandir(folder) as listed:
                for entry in listed:
                    length += len(entry.path)
                    if length > MAX_PATHS_LENGTH:
                        return [boot_dir, *found]
                    if entry.name.casefold() in names:
                        found.append(folder)
                    names.add(entry.name.casefold())
                    is_folder = entry.is_dir(follow_symlinks=False)
                    (folders if is_folder else found).append(Path(entry.path))
        except OSError:
            found.append(folder)
    return found


def _size(path: Path) -> int:
    try:
        return path.lstat().st_size
    except OSError:
        return 0


def _hash_entry(path: Path) -> str:
    try:
        status = path.lstat()
        if not stat.S_ISREG(status.st_mode):
            return NOT_HASHED
        if path.name != CMDLINE or status.st_size > CHUNK_BYTES:
            return sha256_file(path)
        text = FIRSTBOOT_ARGUMENT.sub(b"", path.read_bytes())
        return hashlib.sha256(text).hexdigest()
    except OSError:
        return NOT_HASHED


def hash_boot_dir(boot_dir: Path) -> dict[str, str]:
    # Exception: an entry that lim cannot read or print or that is over the limits stays in the
    # result and never stops the run, else one such entry would keep the boot check from
    # reporting a changed kernel. So does a folder in which a damaged vfat lists a name twice.
    found, total = {}, 0
    for path in sorted(_entries(boot_dir)):
        name = escaped(path.relative_to(boot_dir).as_posix())
        if is_excluded(name):
            continue
        total += _size(path)
        found[name] = NOT_HASHED if total > MAX_BYTES else _hash_entry(path)
    return dict(sorted(found.items()))


def refuse_unhashed(found: Mapping[str, str | None]) -> None:
    unhashed = sorted(path for path, digest in found.items() if digest == NOT_HASHED)
    if unhashed:
        raise LimError(
            f"Refusing to accept {', '.join(unhashed)} on the boot partition: lim finds no "
            "readable regular file there (a link, a special file, a read error or a folder with a "
            "name listed twice), or far more or larger files than a boot partition holds. Check "
            "the partition and delete the entry."
        )


def render(hashes: dict[str, str]) -> str:
    return "".join(f"{hashes[path]}  {path}\n" for path in sorted(hashes))


def write(target: Path, hashes: dict[str, str]) -> None:
    refuse_unhashed(hashes)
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
        removed=tuple(sorted(stored.keys() - current.keys() - DELETED_AT_FIRST_BOOT.keys())),
    )
