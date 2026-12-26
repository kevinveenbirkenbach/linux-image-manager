from pathlib import Path

from lim.core import ui
from lim.core.errors import LimError


def refuse_symlinks(root: Path, path: Path) -> None:
    current = root
    for part in path.relative_to(root).parts:
        current = current / part
        if current.is_symlink():
            raise LimError(f"Refusing to follow the symlink {current} inside {root}.")
        if current.exists() and not (current.is_dir() or current.is_file()):
            raise LimError(f"Refusing to write through the special file {current} inside {root}.")


def names_a_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def may_be_mounted(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return path.is_mount()


def written_at(path: Path) -> int | None:
    try:
        return path.stat().st_mtime_ns
    except FileNotFoundError:
        return None


def read_exact(path: Path) -> str:
    return path.read_bytes().decode(errors="surrogateescape")


def write_exact(path: Path, text: str) -> None:
    path.write_bytes(text.encode(errors="surrogateescape"))


def replace_in_file(search: str, replace: str, path: str | Path) -> None:
    path = Path(path)
    text = path.read_text()
    new_text = text.replace(search, replace)
    if new_text == text:
        raise LimError(f"Search string '{search}' not found in {path}.")
    path.write_text(new_text)


def by_uuid(uuid: str, partition_path: str) -> str:
    if not uuid:
        raise LimError(
            f"{partition_path} shows no UUID, so lim cannot name it in the fstab of the image."
        )
    return f"UUID={uuid}"


def drop_fstab_mount(mount_point: str, path: str | Path) -> None:
    path = Path(path)
    if not path.exists():
        return
    kept = [
        line
        for line in path.read_text().splitlines()
        if line.lstrip().startswith("#") or line.split()[1:2] != [mount_point]
    ]
    path.write_text("".join(f"{line}\n" for line in kept))


def is_vfat_boot_entry(fields: list[str]) -> bool:
    mount_point = fields[1]
    return fields[2] == "vfat" and (mount_point == "/boot" or mount_point.startswith("/boot/"))


def mount_entries(fstab_path: Path) -> list[list[str]]:
    lines = fstab_path.read_text().splitlines() if fstab_path.is_file() else []
    return [
        line.split()
        for line in lines
        if not line.lstrip().startswith("#") and len(line.split()) > len(("source", "target"))
    ]


def vfat_boot_mount_point(fstab_path: Path) -> Path:
    points = [fields[1] for fields in mount_entries(fstab_path) if is_vfat_boot_entry(fields)]
    if len(points) != 1:
        raise LimError(f"{fstab_path} mounts {len(points)} vfat boot partitions; expected one.")
    return Path(points[0])


def ensure_line_in_file(line: str, path: str | Path) -> bool:
    path = Path(path)
    content = path.read_text() if path.exists() else ""
    if line in content.splitlines():
        ui.warning(f"File {path} already contains the following entry:")
        ui.say(line)
        ui.info("Skipped.")
        return False
    with path.open("a") as handle:
        if content and not content.endswith("\n"):
            handle.write("\n")
        handle.write(line + "\n")
    return True
