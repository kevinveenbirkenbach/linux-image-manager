import pytest

from tests.e2e.image import _blockdev, _stage

TARGET_SIZE = 1 << 30


@pytest.fixture
def signer():
    with _stage.signing_key("signer") as key:
        yield key


@pytest.fixture
def foreign_signer():
    with _stage.signing_key("foreign") as key:
        yield key


@pytest.fixture
def world(tmp_path, signer):
    with _stage.opened_world(signer, tmp_path) as world:
        yield world


@pytest.fixture
def image_cache():
    with _stage.image_cache() as folder:
        yield folder


@pytest.fixture
def target(tmp_path):
    with _blockdev.loop_device(tmp_path / "target.img", TARGET_SIZE) as device:
        yield device
