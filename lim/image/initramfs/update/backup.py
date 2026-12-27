import errno
import shutil
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TypeVar

from lim.core import fsutil, ui
from lim.core.errors import LimError
from lim.image.security import boot_rights
from lim.image.security.tang import hashes
from lim.image.session import ImageSession
from lim.storage import tables

BACKUPS_SUBPATH = ".local/share/lim/boot-backups"
RESOLVER_PATH = "etc/resolv.conf"
HASH_STORE_PATH = hashes.HASH_FILE.parent.relative_to("/").as_posix()
ROOT_PATHS = (
    "etc/dropbear",
    "etc/dropbear-initramfs",
    boot_rights.FSTAB_PATH,
    "etc/initcpio",
    "etc/initramfs-tools",
    HASH_STORE_PATH,
    "etc/mkinitcpio.conf",
    RESOLVER_PATH,
    "etc/tor",
)
FIRMWARE_MOUNT = "firmware"
_CANNOT_SWAP = (errno.ENOSPC, errno.EDQUOT, errno.EBUSY)

Result = TypeVar("Result")


class RestoreError(LimError):
    pass


@dataclass(frozen=True)
class Prepared:
    backup_dir: Path
    extra: tuple[str, ...]
    tor_packages: list[str]


def _root_paths(session: ImageSession, extra: tuple[str, ...]) -> tuple[str, ...]:
    if Path(session.boot_bind_target()) == session.root_mount_path / "boot":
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


def _copy_file(source: str | Path, target: str | Path) -> None:
    if not Path(source).is_symlink():
        Path(target).touch(mode=0o600)
    shutil.copy2(source, target, follow_symlinks=False)


def _copy(source: Path, target: Path, skip: set[str]) -> None:
    if source.is_dir() and not source.is_symlink():
        shutil.copytree(
            source,
            target,
            symlinks=True,
            dirs_exist_ok=True,
            copy_function=_copy_file,
            ignore=lambda directory, names: skip & set(names) if directory == str(source) else (),
        )
    elif source.exists() or source.is_symlink():
        target.parent.mkdir(parents=True, exist_ok=True)
        _copy_file(source, target)


def offline_parent(home: Path, name: str) -> Path:
    return home / BACKUPS_SUBPATH / name


def create(parent: Path, session: ImageSession, extra: tuple[str, ...]) -> Path:
    _refuse_linked_parents(session, extra)
    stamp = datetime.now().astimezone().strftime("%Y%m%dT%H%M%S.%f")
    backup_dir = parent / stamp
    backup_dir.mkdir(mode=0o700, parents=True)
    backup_dir.chmod(0o700)
    for live, saved, skip in _pairs(backup_dir, session, extra):
        _copy(live, saved, skip)
    ui.info(
        f"Backed up the boot side, private keys included, to {backup_dir}; delete that folder "
        "once the device has booted."
    )
    return backup_dir


def _prunable(child: Path, skip: set[str]) -> bool:
    return child.name not in skip and (child.is_symlink() or not child.is_mount())


def _prune(live: Path, saved: Path, skip: set[str]) -> None:
    if live.is_dir() and not live.is_symlink():
        for child in live.iterdir():
            if _prunable(child, skip):
                _prune(child, saved / child.name, set())
        if not saved.is_dir():
            live.rmdir()
    elif live.is_symlink() or saved.is_symlink() or not saved.exists():
        live.unlink()


def restore_resolver(backup_dir: Path, session: ImageSession) -> None:
    live = session.root_mount_path / RESOLVER_PATH
    fsutil.refuse_symlinks(session.root_mount_path, live.parent)
    if live.exists() or live.is_symlink():
        live.unlink()
    _copy(backup_dir / "root" / RESOLVER_PATH, live, set())


def _put_back(saved: Path, live: Path, skip: set[str]) -> None:
    if not (live.is_file() and saved.is_file()):
        _copy(saved, live, skip)
        return
    try:
        tables.replace_file(live, saved.read_bytes())
    except OSError as exc:
        if exc.errno not in _CANNOT_SWAP:
            raise
        _copy(saved, live, skip)
    else:
        shutil.copystat(saved, live)


def restore(backup_dir: Path, session: ImageSession, extra: tuple[str, ...]) -> None:
    ui.warning(f"Restoring the boot side from {backup_dir}...")
    _refuse_linked_parents(session, extra)
    for live, saved, skip in _pairs(backup_dir, session, extra):
        if live.exists() or live.is_symlink():
            _prune(live, saved, skip)
        _put_back(saved, live, skip)


def _restore_or_fail(prepared: Prepared, session: ImageSession, failure: BaseException) -> None:
    try:
        restore(prepared.backup_dir, session, prepared.extra)
    except (OSError, LimError) as exc:
        raise RestoreError(
            f"Boot update failed ({failure!r}) and restoring the backup failed too ({exc}); "
            f"restore {prepared.backup_dir} by hand."
        ) from failure


def with_rollback(prepared: Prepared, session: ImageSession, step: Callable[[], Result]) -> Result:
    try:
        return step()
    except BaseException as exc:
        if prepared.tor_packages:
            ui.warning(
                f"The rollback removes no packages: {' '.join(prepared.tor_packages)} may stay "
                "installed in the image."
            )
        _restore_or_fail(prepared, session, exc)
        if not isinstance(exc, Exception):
            ui.warning(f"Restored the backup {prepared.backup_dir}.")
            raise
        raise LimError(
            f"Boot update failed ({exc}); restored the backup {prepared.backup_dir}."
        ) from exc
