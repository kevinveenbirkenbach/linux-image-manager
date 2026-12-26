import pytest

from tests.e2e.image import blockdev, stage

TARGET_SIZE = 1 << 30


@pytest.fixture
def signer():
    with stage.signing_key("signer") as key:
        yield key


@pytest.fixture
def foreign_signer():
    with stage.signing_key("foreign") as key:
        yield key


@pytest.fixture
def world(tmp_path, signer):
    with stage.opened_world(signer, tmp_path) as world:
        yield world


@pytest.fixture
def image_cache():
    with stage.image_cache() as folder:
        yield folder


@pytest.fixture
def target(tmp_path):
    with blockdev.loop_device(tmp_path / "target.img", TARGET_SIZE) as device:
        yield device
