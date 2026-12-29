import os
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from lim.core import luks

ALLOW_KEY_FILES = "--allow-key-files"
PATHS = (luks.CRYPTTAB_PATH, luks.FSTAB_PATH, luks.LUKS_KEY_DIRECTORY)


def beside(path: Path, state: str) -> Path:
    real = path.resolve()
    return real.with_name(f".{real.name}.lim-e2e-{state}")


def _is_folder(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink()


def _remove(path: Path) -> None:
    if _is_folder(path):
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _copy(source: str | Path, target: str | Path) -> None:
    shutil.copy2(source, target)
    status = Path(source).stat()
    os.chown(target, status.st_uid, status.st_gid)


def _save(path: Path) -> None:
    saving = beside(path, "saving")
    if path.is_dir():
        shutil.copytree(path, saving, symlinks=True, copy_function=_copy)
    elif path.exists():
        _copy(path, saving)
    else:
        return
    saving.rename(beside(path, "saved"))


def _put_back(saved: Path, path: Path) -> None:
    if not _is_folder(saved):
        saved.replace(path)
        return
    path.mkdir(exist_ok=True)
    names = sorted(entry.name for entry in saved.iterdir())
    for name in names:
        _put_back(saved / name, path / name)
    for entry in path.iterdir():
        if entry.name not in names:
            _remove(entry)
    shutil.copystat(saved, path)
    saved.rmdir()


def _restore(path: Path) -> None:
    saved = beside(path, "saved")
    if saved.exists():
        _put_back(saved, path.resolve())
    else:
        _remove(path.resolve())


def _refuse_left_copies(paths: tuple[Path, ...]) -> None:
    copies = [beside(path, state) for path in paths for state in ("saved", "saving")]
    left = [str(copy) for copy in copies if copy.exists()]
    if left:
        pytest.fail(
            f"An earlier run was stopped before it could put back {', '.join(left)}. Compare each "
            "with the file it was saved from, put back what is missing and delete the copy.",
            pytrace=False,
        )


def _refuse_key_files(paths: tuple[Path, ...]) -> None:
    held = [str(path) for path in paths if path.is_dir() and any(path.iterdir())]
    if held:
        pytest.fail(
            f"{', '.join(held)} already holds key files. This test changes "
            f"{', '.join(map(str, paths))}: run it on a machine that you can throw away, or allow "
            f"it with {ALLOW_KEY_FILES}.",
            pytrace=False,
        )


@contextmanager
def kept(paths: tuple[Path, ...], *, allowed: bool) -> Iterator[None]:
    _refuse_left_copies(paths)
    if not allowed:
        _refuse_key_files(paths)
    saved = []
    usual = os.umask(0o077)
    try:
        try:
            for path in paths:
                _save(path)
                saved.append(path)
        finally:
            os.umask(usual)
        yield
    finally:
        for path in saved:
            _restore(path)
