import pytest

from tests.e2e.image import _answers, _blockdev, _stage
from tests.e2e.image.guided import _guided_build
from tests.e2e.image.guided._initramfs import Initramfs
from tests.e2e.image.guided.weekly import _build, _stand_in
from tests.e2e.image.guided.weekly.checks import _disk, _host_keys, _systems
from tests.e2e.image.source import _artifacts

pytestmark = [pytest.mark.e2e_root]

BROKEN_MKINITCPIO = _artifacts.FIXTURES / "broken/mkinitcpio.sh"


def test_a_tool_of_the_image_fails(world, target, operator, public_key, tmp_path):
    _stage.publish_rootfs(world, tmp_path, _stand_in.tools_with(BROKEN_MKINITCPIO))
    steps = _answers.guided_arch(target, str(public_key))
    _build.run(_stand_in.order(operator, target, world, ()), steps)


def test_a_question_never_comes(world, target, operator, tmp_path):
    _stage.publish_rootfs(world, tmp_path, _artifacts.stand_ins())
    steps = _answers.guided_arch(target, str(tmp_path / "missing.pub"))
    _build.run(_stand_in.order(operator, target, world, ()), steps)


def test_a_question_of_a_pi_never_comes(world, target, operator, tmp_path):
    steps = _answers.guided_pi4(target, str(tmp_path / "missing.pub"))
    _build.run(_stand_in.order(operator, target, world, _systems.RASPIOS.options), steps)


def test_the_disk_has_another_passphrase(target, operator, tmp_path):
    _stand_in.partition(target)
    _stand_in.encrypt(f"{target}p2", "another passphrase")
    with _disk.opened(_systems.ARCH, _guided_build.Order(operator, target, [], {}, 0), tmp_path):
        pass


def test_the_disk_does_not_open_a_second_time(target, operator, tmp_path):
    _stand_in.partition(target)
    _stand_in.encrypt(f"{target}p2", _answers.LUKS_PHRASE)
    _blockdev.value(["mkfs.vfat", f"{target}p1"])
    taken = f"lim-e2e-check-{target.removeprefix('/dev/')}"
    with (
        _blockdev.unlocked(f"{target}p2", _answers.LUKS_PHRASE, taken),
        _disk.opened(_systems.ARCH, _guided_build.Order(operator, target, [], {}, 0), tmp_path),
    ):
        pass


def test_the_initramfs_holds_another_host_key(tmp_path):
    served = tmp_path / "etc/dropbear/dropbear_rsa_host_key"
    served.parent.mkdir(parents=True)
    served.write_text(_stand_in.PRIVATE_KEY)
    image = tmp_path / "initramfs-linux.img"
    _blockdev.value(["bsdtar", "-C", str(tmp_path), "-cf", str(image), "--format", "newc", "etc"])
    known_hosts = tmp_path / "known_hosts"
    known_hosts.write_text("boot.lim-e2e ssh-rsa c29tZWJvZHkgZWxzZQ==\n")
    _host_keys.assert_pins_are_served(Initramfs(image, tmp_path), known_hosts)
