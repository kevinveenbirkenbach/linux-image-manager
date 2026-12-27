from dataclasses import replace
from pathlib import Path

import pytest

from lim.image.security import hostkeys
from tests.e2e.image import answers, blockdev, prerequisites
from tests.e2e.image.guided.weekly import _stand_in
from tests.e2e.image.guided.weekly.checks import _disk
from tests.e2e.image.source import artifacts

pytestmark = [
    pytest.mark.e2e_root,
    prerequisites.root_tools(),
    prerequisites.raspberry_chroot(),
    prerequisites.cross_arch_ready(),
]

WRONG_UUID = "0badcafe-0000-4000-8000-00000badcafe"


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return _stand_in.built(tmp_path_factory.mktemp("built"))


@pytest.fixture
def finished(built, tmp_path):
    return _stand_in.copied(built, tmp_path)


def _rewrite(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))


def _take_out(image: Path, member: str) -> None:
    changed = image.with_suffix(".new")
    options = ["--format", "newc", "--exclude", member]
    blockdev.value(["bsdtar", "-cf", str(changed), *options, f"@{image}"])
    changed.replace(image)


def _refusal(finished: _disk.Finished) -> str:
    with pytest.raises(AssertionError) as refused:
        _disk.assert_complete(finished)
    return str(refused.value)


def test_the_finished_disk_passes(finished):
    _disk.assert_complete(finished)


@pytest.mark.parametrize(
    "member",
    ["root/.ssh/authorized_keys", "usr/bin/cryptsetup", "usr/bin/dropbear", "usr/bin/tor"],
)
def test_an_initramfs_that_lacks_a_part_of_the_unlock_is_refused(finished, member):
    _take_out(finished.disk.boot / "initramfs-linux.img", member)
    assert _refusal(finished) == f"initramfs-linux.img lacks {member}"


def test_an_initramfs_that_cannot_be_read_is_refused(finished):
    (finished.disk.boot / "initramfs-linux.img").write_text("cut off")
    assert _refusal(finished).startswith("initramfs-linux.img cannot be read: ")


def test_an_initramfs_with_another_public_key_is_refused(finished):
    finished = replace(finished, public_key="ssh-ed25519 AAAA-of-somebody-else\n")
    assert "holds the key" in _refusal(finished)


@pytest.mark.parametrize(
    ("folder", "name", "place"),
    [
        ("root", "etc/fstab", "etc/fstab"),
        ("root", "etc/crypttab", "etc/crypttab"),
        ("boot", "cmdline.txt", "the kernel command line"),
    ],
)
def test_a_wrong_uuid_is_refused(finished, folder, name, place):
    _rewrite(getattr(finished.disk, folder) / name, finished.disk.luks_uuid, WRONG_UUID)
    refusal = _refusal(finished)
    assert refusal.startswith(f"{place} names ")
    assert WRONG_UUID in refusal


def test_a_wrong_uuid_in_the_boot_script_is_refused(finished):
    arguments = " ".join(finished.disk.kernel_arguments())
    script = finished.disk.boot / "boot.scr"
    script.write_text(f"setenv bootargs {arguments}\n")
    _disk.assert_complete(finished)
    _rewrite(script, finished.disk.luks_uuid, WRONG_UUID)
    assert _refusal(finished).startswith("the kernel command line names ")


@pytest.mark.parametrize(
    ("second", "refusal"),
    [
        ("root=/dev/mmcblk0p2", "names /dev/mmcblk0p2, which is not on this disk"),
        ("root=179:2", "starts from cryptdevice="),
        ("cryptdevice=179:2:other", "starts from cryptdevice="),
    ],
)
def test_a_second_root_on_the_command_line_is_refused(finished, second, refusal):
    _rewrite(finished.disk.boot / "cmdline.txt", "rootwait", f"rootwait {second}")
    assert _refusal(finished).startswith(f"the kernel command line {refusal}")


def test_a_kernel_without_an_initramfs_is_refused(finished):
    modules = finished.disk.root / "usr/lib/modules/6.1.0-second"
    modules.mkdir()
    (modules / "modules.builtin").touch()
    assert _refusal(finished) == "no initramfs belongs to the installed kernel 6.1.0-second"


def test_a_host_key_of_the_image_is_refused(finished):
    kept = finished.disk.root / artifacts.STOCK_HOST_KEY
    kept.write_text("stock host key of the image\n")
    assert _refusal(finished).endswith(artifacts.STOCK_HOST_KEY)


def test_a_pin_of_another_device_is_refused(finished):
    alias = hostkeys.host_key_alias(answers.HOSTNAME)
    pinned = finished.known_hosts.read_text()
    other = hostkeys.replace_known_hosts(pinned, alias, ["ssh-rsa c29tZWJvZHkgZWxzZQ=="])
    finished.known_hosts.write_text(other)
    assert _refusal(finished) == "initramfs-linux.img does not hold the pinned host key ssh-rsa"
