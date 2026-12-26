import pytest

from tests.e2e.image import answers, prerequisites, stage
from tests.e2e.image.guided import build, disk
from tests.e2e.image.source import artifacts

pytestmark = [
    pytest.mark.e2e_root,
    prerequisites.root_tools(),
    prerequisites.raspberry_chroot(),
    prerequisites.cross_arch_ready(),
]

BUILD_TIMEOUT = 600


def test_guided_arch_build_ends_with_a_disk_any_socket_can_boot(
    world, target, operator, public_key, tmp_path
):
    stage.publish_rootfs(world, tmp_path, artifacts.stand_ins())
    build.run_guided(
        build.Order(operator, target, world.lim_arguments([]), world.lim_env(), BUILD_TIMEOUT),
        answers.guided_arch(target, str(public_key)),
    )
    with disk.opened(target, tmp_path) as finished:
        disk.assert_found_by_uuid(finished)
        assert {"udev", "netconf", "tor", "dropbear", "encryptssh"} <= set(finished.hooks())
        assert (finished.root / "etc/dropbear/root_key").read_text() == build.PUBLIC_KEY
        assert (finished.root / "home/pi/.ssh/authorized_keys").read_text() == build.PUBLIC_KEY
    build.assert_unlock_target_saved(operator, finished.luks_uuid)
