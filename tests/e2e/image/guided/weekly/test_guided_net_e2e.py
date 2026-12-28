import os

import pytest

from tests.e2e.image import _blockdev, _prerequisites, _stage
from tests.e2e.image.guided import _guided_build
from tests.e2e.image.guided.weekly import _build
from tests.e2e.image.guided.weekly.checks import _disk, _kernels, _systems
from tests.e2e.image.source._signing import lim_home

pytestmark = [
    pytest.mark.e2e_root,
    pytest.mark.e2e_net,
    _prerequisites.root_tools(),
    _prerequisites.cross_arch_ready(),
]

CARD_SIZE = 16 << 30
SHARE_OF_LIM = 0.75


@pytest.fixture
def card(tmp_path):
    with _blockdev.loop_device(tmp_path / "card.img", CARD_SIZE) as device:
        yield device


@pytest.fixture(params=[_systems.ARCH, _systems.RASPIOS], ids=["arch", "raspios"])
def system(request):
    return request.param


@pytest.fixture
def order(operator, card, system):
    gnupg = lim_home()
    timeout = int(os.environ["LIM_E2E_LIMIT_MINUTES"]) * 60 * SHARE_OF_LIM
    try:
        arguments = [*system.options, "--auto-confirm"]
        yield _guided_build.Order(operator, card, arguments, _stage.lim_env(gnupg.path), timeout)
    finally:
        gnupg.close()


def test_todays_image_becomes_an_unlockable_disk(order, system, public_key, tmp_path):
    output = _build.run(order, system.steps(order.target, str(public_key)))
    _build.assert_nothing_is_left(order.target, output)
    downloaded = _build.downloaded_image(order.operator, system.download)
    assert _blockdev.loops_on(downloaded) == []
    with _disk.opened(system, order, tmp_path) as finished:
        _disk.assert_complete(finished)
        images = _kernels.initramfs_of_every_kernel(finished.disk, system.initramfs)
        started = [each for each in images if each.image.match(system.initramfs[0])]
        assert system.started_by_pi_4 in [each.image.name for each in started]
        for initramfs in started:
            initramfs.assert_reaches_the_network_of_a_pi_4()
        _guided_build.assert_unlock_target_saved(order.operator, finished.disk.luks_uuid)
