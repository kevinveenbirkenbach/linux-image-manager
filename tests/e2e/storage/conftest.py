from pathlib import Path

import pytest

from tests.e2e._dialog import MAIN_PATH, Outcome, Step
from tests.e2e.storage import _blockdev
from tests.e2e.storage._dialogue import lim_env, lim_ok
from tests.e2e.storage.registry import _registry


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


@pytest.fixture
def boot_registry(request):
    allowed = request.config.getoption(_registry.ALLOW_KEY_FILES)
    with _registry.kept(_registry.PATHS, allowed=allowed):
        yield
