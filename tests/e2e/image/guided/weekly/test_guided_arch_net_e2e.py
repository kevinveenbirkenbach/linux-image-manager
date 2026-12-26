import os

import pytest

from tests.e2e.image import blockdev, prerequisites, stage
from tests.e2e.image.guided import build
from tests.e2e.image.guided.weekly import _build
from tests.e2e.image.guided.weekly.checks import _disk, _kernels
from tests.e2e.image.source.signing import lim_home

pytestmark = [
    pytest.mark.e2e_root,
    pytest.mark.e2e_net,
    prerequisites.root_tools(),
    prerequisites.cross_arch_ready(),
]

CARD_SIZE = 16 << 30
SHARE_OF_LIM = 0.75


@pytest.fixture
def card(tmp_path):
    with blockdev.loop_device(tmp_path / "card.img", CARD_SIZE) as device:
        yield device


@pytest.fixture
def order(operator, card):
    gnupg = lim_home()
    timeout = int(os.environ["LIM_E2E_LIMIT_MINUTES"]) * 60 * SHARE_OF_LIM
    try:
        arguments = ["--type", "guided", "--auto-confirm"]
        yield build.Order(operator, card, arguments, stage.lim_env(gnupg.path), timeout)
    finally:
        gnupg.close()


def test_todays_arch_image_becomes_an_unlockable_disk(order, public_key, tmp_path):
    output = _build.run(order, public_key)
    _build.assert_nothing_is_left(order.target, output)
    with _disk.opened(order, tmp_path) as finished:
        _disk.assert_complete(finished)
        started = finished.disk.boot / "initramfs-linux.img"
        images = _kernels.initramfs_of_every_kernel(finished.disk)
        assert started in [initramfs.image for initramfs in images]
        for initramfs in images:
            initramfs.assert_reaches_the_network_of_a_pi_4()
        build.assert_unlock_target_saved(order.operator, finished.disk.luks_uuid)
