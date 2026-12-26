import pytest

from tests.e2e.image import answers, blockdev, prerequisites, stage
from tests.e2e.image.guided import build, disk
from tests.e2e.image.guided.initramfs import Initramfs
from tests.e2e.image.source.signing import lim_home

pytestmark = [
    pytest.mark.e2e_root,
    pytest.mark.e2e_net,
    prerequisites.root_tools(),
    prerequisites.cross_arch_ready(),
]

BUILD_TIMEOUT = 4 * 3600
CARD_SIZE = 16 << 30


@pytest.fixture
def card(tmp_path):
    with blockdev.loop_device(tmp_path / "card.img", CARD_SIZE) as device:
        yield device


@pytest.fixture
def order(operator, card):
    gnupg = lim_home()
    try:
        arguments = ["--type", "guided", "--auto-confirm"]
        yield build.Order(operator, card, arguments, stage.lim_env(gnupg.path), BUILD_TIMEOUT)
    finally:
        gnupg.close()


def test_todays_arch_image_becomes_an_unlockable_disk(order, public_key, tmp_path):
    print(build.run_guided(order, answers.guided_arch(order.target, str(public_key))))
    with disk.opened(order.target, tmp_path) as finished:
        disk.assert_found_by_uuid(finished)
        [modules] = (finished.root / "usr/lib/modules").iterdir()
        initramfs = Initramfs(finished.boot / "initramfs-linux.img", modules)
        initramfs.assert_unlockable_by(build.PUBLIC_KEY)
        initramfs.assert_reaches_the_network_of_a_pi_4()
    build.assert_unlock_target_saved(order.operator, finished.luks_uuid)
