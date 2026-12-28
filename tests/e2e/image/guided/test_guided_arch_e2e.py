import pytest

from tests.e2e.image import _answers, _prerequisites, _stage
from tests.e2e.image.guided import _guided_build, _opened_disk
from tests.e2e.image.source import _artifacts

pytestmark = [
    pytest.mark.e2e_root,
    _prerequisites.root_tools(),
    _prerequisites.raspberry_chroot(),
    _prerequisites.cross_arch_ready(),
]

BUILD_TIMEOUT = 600


def test_guided_arch_build_ends_with_a_disk_any_socket_can_boot(
    world, target, operator, public_key, tmp_path
):
    _stage.publish_rootfs(world, tmp_path, _artifacts.stand_ins())
    _guided_build.run_guided(
        _guided_build.Order(
            operator, target, world.lim_arguments([]), world.lim_env(), BUILD_TIMEOUT
        ),
        _answers.guided_arch(target, str(public_key)),
    )
    with _opened_disk.opened(target, tmp_path) as finished:
        _opened_disk.assert_found_by_uuid(finished)
        assert {"udev", "netconf", "tor", "dropbear", "encryptssh"} <= set(finished.hooks())
        assert (finished.root / "etc/dropbear/root_key").read_text() == _guided_build.PUBLIC_KEY
        assert (
            finished.root / "home/pi/.ssh/authorized_keys"
        ).read_text() == _guided_build.PUBLIC_KEY
    _guided_build.assert_unlock_target_saved(operator, finished.luks_uuid)
