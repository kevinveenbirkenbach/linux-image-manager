import shutil
from pathlib import Path

import pytest

from lim.core import luks
from lim.storage.common import StorageTarget
from tests.e2e.storage import blockdev

BOOT_REGISTRY_PATHS = (luks.CRYPTTAB_PATH, luks.FSTAB_PATH, luks.LUKS_KEY_DIRECTORY)


@pytest.fixture
def drives():
    targets: list[StorageTarget] = []

    def attach(backing: Path, *, partscan: bool) -> StorageTarget:
        targets.append(blockdev.attach(backing, partscan=partscan))
        return targets[-1]

    yield attach
    blockdev.release_all(targets)


def _save(path: Path, copy: Path) -> None:
    if path.is_dir():
        shutil.copytree(path, copy, symlinks=True)
    elif path.exists():
        shutil.copy2(path, copy)


def _restore(path: Path, copy: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    if copy.is_dir():
        shutil.copytree(copy, path, symlinks=True)
    elif copy.exists():
        shutil.copy2(copy, path)
    elif path.exists():
        path.unlink()


@pytest.fixture
def boot_registry(tmp_path):
    saved = tmp_path / "etc-backup"
    saved.mkdir()
    for path in BOOT_REGISTRY_PATHS:
        _save(path, saved / path.name)
    yield
    for path in BOOT_REGISTRY_PATHS:
        _restore(path, saved / path.name)
