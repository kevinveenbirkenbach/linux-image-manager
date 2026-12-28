import pytest

from tests.e2e.fixtures import account
from tests.e2e.image import _blockdev, _stage
from tests.e2e.image.conftest import TARGET_SIZE
from tests.e2e.image.guided.raspios import _flow as flow
from tests.e2e.image.source import _raspios as raspios


@pytest.fixture(scope="package")
def built(tmp_path_factory):
    workdir = tmp_path_factory.mktemp("guided-raspios")
    with (
        _stage.signing_key("signer") as signer,
        _stage.opened_world(signer, workdir) as world,
        account.throwaway() as operator,
    ):
        image = raspios.image_xz(workdir / "raspios.img.xz", workdir, ()).read_bytes()
        world.publish_disk(image, image)
        backing = workdir / "finished.img"
        with (
            _blockdev.loop_device(backing, TARGET_SIZE) as target,
            flow.bench(world, operator) as opened,
        ):
            yield flow.built(opened, target, backing)


@pytest.fixture
def bench(world, operator):
    with flow.bench(world, operator) as opened:
        yield opened


@pytest.fixture
def disk_copy(built, tmp_path):
    copy = tmp_path / "copy.img"
    _blockdev.copy_sparse(built.backing, copy)
    with _blockdev.attached_loop(copy) as device:
        yield device
