import tarfile

import pytest

from tests.e2e.fixtures import account
from tests.e2e.image import answers, blockdev, stage
from tests.e2e.image.guided import build
from tests.e2e.image.guided.initramfs import Initramfs
from tests.e2e.image.guided.weekly import _build, _stand_in
from tests.e2e.image.guided.weekly.checks import _disk, _host_keys
from tests.e2e.image.source import artifacts

pytestmark = [pytest.mark.e2e_root]

BROKEN_MKINITCPIO = artifacts.FIXTURES / "broken/mkinitcpio.sh"


def test_a_tool_of_the_image_fails(world, target, operator, public_key, tmp_path):
    stage.publish_rootfs(world, tmp_path, _stand_in.tools_with(BROKEN_MKINITCPIO))
    _build.run(_stand_in.order(operator, target, world), public_key)


def test_a_question_never_comes(world, target, operator, tmp_path):
    stage.publish_rootfs(world, tmp_path, artifacts.stand_ins())
    _build.run(_stand_in.order(operator, target, world), tmp_path / "missing.pub")


def test_the_disk_has_another_passphrase(target, operator, tmp_path):
    _stand_in.partition(target)
    _stand_in.encrypt(f"{target}p2", "another passphrase")
    with _disk.opened(build.Order(operator, target, [], {}, 0), tmp_path):
        pass


def test_the_disk_does_not_open_a_second_time(target, operator, tmp_path):
    _stand_in.partition(target)
    _stand_in.encrypt(f"{target}p2", answers.LUKS_PHRASE)
    blockdev.value(["mkfs.vfat", f"{target}p1"])
    images = account.HOME_BASE / operator / "Software/Images"
    images.mkdir(parents=True)
    tarfile.open(images / "empty.tar.gz", "w:gz").close()
    taken = f"lim-e2e-check-{target.removeprefix('/dev/')}"
    with (
        blockdev.unlocked(f"{target}p2", answers.LUKS_PHRASE, taken),
        _disk.opened(build.Order(operator, target, [], {}, 0), tmp_path),
    ):
        pass


def test_the_initramfs_holds_another_host_key(tmp_path):
    served = tmp_path / "etc/dropbear/dropbear_rsa_host_key"
    served.parent.mkdir(parents=True)
    served.write_text(_stand_in.PRIVATE_KEY)
    image = tmp_path / "initramfs-linux.img"
    blockdev.value(["bsdtar", "-C", str(tmp_path), "-cf", str(image), "--format", "newc", "etc"])
    known_hosts = tmp_path / "known_hosts"
    known_hosts.write_text("boot.lim-e2e ssh-rsa c29tZWJvZHkgZWxzZQ==\n")
    _host_keys.assert_pins_are_served(Initramfs(image, tmp_path), known_hosts)
