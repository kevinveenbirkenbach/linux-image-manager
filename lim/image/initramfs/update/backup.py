import shutil
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

from lim.core import fsutil, ui
from lim.image.session import ImageSession

BACKUPS_SUBPATH = ".local/share/lim/boot-backups"
RESOLVER_PATH = "etc/resolv.conf"
ROOT_PATHS = (
    "etc/dropbear",
    "etc/dropbear-initramfs",
    "etc/initcpio",
    "etc/initramfs-tools",
    "etc/mkinitcpio.conf",
    RESOLVER_PATH,
    "etc/tor",
)


FIRMWARE_MOUNT = "firmware"


def _root_paths(session: ImageSession, extra: tuple[str, ...]) -> tuple[str, ...]:
    if session.boot_bind_target() == f"{session.root_mount_path}/boot":
        return (*ROOT_PATHS, *extra)
    return ("boot", *ROOT_PATHS, *extra)


def _refuse_linked_parents(session: ImageSession, extra: tuple[str, ...]) -> None:
    root = session.root_mount_path
    for relative in _root_paths(session, extra):
        fsutil.refuse_symlinks(root, (root / relative).parent)


def _pairs(
    backup_dir: Path, session: ImageSession, extra: tuple[str, ...]
) -> Iterator[tuple[Path, Path, set[str]]]:
    yield session.boot_mount_path, backup_dir / "boot", set()
    for relative in _root_paths(session, extra):
        skip = {FIRMWARE_MOUNT} if relative == "boot" else set()
        yield session.root_mount_path / relative, backup_dir / "root" / relative, skip


def _copy(source: Path, target: Path, skip: set[str]) -> None:
    if source.is_dir() and not source.is_symlink():
        shutil.copytree(
            source,
            target,
            symlinks=True,
            dirs_exist_ok=True,
            ignore=lambda directory, names: skip & set(names) if directory == str(source) else (),
        )
    elif source.exists() or source.is_symlink():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target, follow_symlinks=False)


def create(home: Path, name: str, session: ImageSession, extra: tuple[str, ...]) -> Path:
    _refuse_linked_parents(session, extra)
    stamp = datetime.now().astimezone().strftime("%Y%m%dT%H%M%S.%f")
    backup_dir = home / BACKUPS_SUBPATH / name / stamp
    backup_dir.mkdir(mode=0o700, parents=True)
    backup_dir.chmod(0o700)
    for live, saved, skip in _pairs(backup_dir, session, extra):
        _copy(live, saved, skip)
    ui.info(f"Backed up the boot side to {backup_dir}.")
    return backup_dir


def _prune(live: Path, saved: Path, *, top: bool) -> None:
    if live.is_dir() and not live.is_symlink():
        if not top and live.is_mount():
            return
        for child in live.iterdir():
            _prune(child, saved / child.name, top=False)
        if not saved.is_dir():
            live.rmdir()
    elif live.is_symlink() or saved.is_symlink() or not saved.exists():
        live.unlink()


def restore_resolver(backup_dir: Path, session: ImageSession) -> None:
    live = session.root_mount_path / RESOLVER_PATH
    if live.exists() or live.is_symlink():
        live.unlink()
    _copy(backup_dir / "root" / RESOLVER_PATH, live, set())


def restore(backup_dir: Path, session: ImageSession, extra: tuple[str, ...]) -> None:
    ui.warning(f"Restoring the boot side from {backup_dir}...")
    _refuse_linked_parents(session, extra)
    for live, saved, skip in _pairs(backup_dir, session, extra):
        if live.exists() or live.is_symlink():
            _prune(live, saved, top=True)
        _copy(saved, live, skip)
