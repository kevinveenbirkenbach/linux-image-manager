import pytest

from tests.e2e.image import _answers, _prerequisites, _stage
from tests.e2e.image.guided import _guided_build, _opened_disk
from tests.e2e.image.guided.weekly import _build, _stand_in
from tests.e2e.image.source import _artifacts

pytestmark = [
    pytest.mark.e2e_root,
    _prerequisites.root_tools(),
    _prerequisites.raspberry_chroot(),
    _prerequisites.cross_arch_ready(),
]

PACMAN_SETTINGS = "etc/pacman.conf"
BROKEN_PACMAN_KEY = _artifacts.FIXTURES / "broken/pacman-key.sh"


def _pacman_syncs(root):
    calls = (root / _artifacts.TOOL_LOG).read_text().splitlines()
    return [call for call in calls if call.startswith("pacman ") and " -S" in call]


def test_guided_arch_build_ends_with_a_disk_any_socket_can_boot(
    world, target, operator, public_key, tmp_path
):
    _stage.publish_rootfs(world, tmp_path, _artifacts.stand_ins())
    output = _guided_build.run_guided(
        _stand_in.order(operator, target, world, ()), _answers.guided_arch(target, str(public_key))
    )
    with _opened_disk.opened(target, tmp_path) as finished:
        _opened_disk.assert_found_by_uuid(finished)
        assert {"udev", "netconf", "tor", "dropbear", "encryptssh"} <= set(finished.hooks())
        assert (finished.root / "etc/dropbear/root_key").read_text() == _guided_build.PUBLIC_KEY
        assert (
            finished.root / "home/pi/.ssh/authorized_keys"
        ).read_text() == _guided_build.PUBLIC_KEY
        first, *later = _pacman_syncs(finished.root)
        assert first.endswith(" -Syyu")
        assert later
        settings = (finished.root / PACMAN_SETTINGS).read_bytes()
        assert settings == (_artifacts.ROOTFS / PACMAN_SETTINGS).read_bytes()
    _guided_build.assert_unlock_target_saved(operator, finished.luks_uuid)
    assert "Saved unlock target" in output
    assert "Pinned the initramfs host key" in output


def test_a_failed_key_step_leaves_nothing_of_the_image_open(
    world, target, operator, public_key, tmp_path
):
    _stage.publish_rootfs(world, tmp_path, _stand_in.tools_with(BROKEN_PACMAN_KEY))
    with pytest.raises(AssertionError) as failed:
        _guided_build.run_guided(
            _stand_in.order(operator, target, world, ()),
            _answers.guided_arch(target, str(public_key)),
        )
    said = str(failed.value)
    assert "The keyring file archlinuxarm does not exist" in said
    _build.assert_nothing_is_left(target, said)
