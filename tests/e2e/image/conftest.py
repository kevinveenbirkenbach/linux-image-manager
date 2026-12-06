import hashlib
import uuid

import pytest

from tests.e2e.image import blockdev, stage
from tests.e2e.image.source.mirror import Mirror
from tests.e2e.image.source.signing import GpgHome, SigningKey, lim_home

TARGET_SIZE = 1 << 30


@pytest.fixture
def signer():
    home = GpgHome("lim-sig-")
    try:
        yield SigningKey(home, "lim e2e signer <signer@lim.invalid>")
    finally:
        home.close()


@pytest.fixture
def foreign_signer():
    home = GpgHome("lim-foreign-")
    try:
        yield SigningKey(home, "lim e2e foreign <foreign@lim.invalid>")
    finally:
        home.close()


@pytest.fixture
def world(tmp_path, signer):
    lim_gnupg = lim_home()
    mirror = Mirror()
    mirror.start()
    try:
        world = stage.World(
            mirror,
            signer,
            lim_gnupg.path,
            tmp_path,
            uuid.uuid4().hex[:12],
            hashlib.sha256(b"").hexdigest(),
        )
        world.publish_key()
        yield world
    finally:
        mirror.stop()
        lim_gnupg.close()


@pytest.fixture
def image_cache():
    with stage.image_cache() as folder:
        yield folder


@pytest.fixture
def target(tmp_path):
    with blockdev.loop_device(tmp_path / "target.img", TARGET_SIZE) as device:
        yield device
