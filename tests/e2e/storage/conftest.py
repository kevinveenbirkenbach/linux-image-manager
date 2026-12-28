import os
import shutil
from pathlib import Path

import pytest

from lim.core import luks
from tests.e2e._dialog import MAIN_PATH, Outcome, Step
from tests.e2e.storage import _blockdev
from tests.e2e.storage._dialogue import lim_env, lim_ok

BOOT_REGISTRY_PATHS = (luks.CRYPTTAB_PATH, luks.FSTAB_PATH, luks.LUKS_KEY_DIRECTORY)


@pytest.fixture
def lim(tmp_path):
    env = lim_env(tmp_path)

    def run(command: str, steps: list[Step]) -> Outcome:
        return lim_ok(main_path=MAIN_PATH, command=command, steps=steps, env=env)

    return run


@pytest.fixture
def drives():
    attached: list[_blockdev.Drive] = []
    folders = set(_blockdev.MEDIA.glob("encrypteddrive-*"))

    def attach(backing: Path, *, partscan: bool) -> _blockdev.Drive:
        attached.append(_blockdev.attach(backing, partscan=partscan))
        return attached[-1]

    yield attach
    _blockdev.release_all(attached, folders)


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
    usual = os.umask(0o077)
    try:
        for path in BOOT_REGISTRY_PATHS:
            _restore(path, saved / path.name)
    finally:
        os.umask(usual)
    shutil.rmtree(saved)
