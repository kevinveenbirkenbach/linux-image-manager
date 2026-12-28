from dataclasses import replace

import pytest

from lim.image.security import hostkeys
from tests.e2e.image import _answers, _prerequisites
from tests.e2e.image.guided.weekly import _stand_in
from tests.e2e.image.guided.weekly.checks import _disk
from tests.e2e.image.source import _artifacts

pytestmark = [
    pytest.mark.e2e_root,
    _prerequisites.root_tools(),
    _prerequisites.raspberry_chroot(),
    _prerequisites.cross_arch_ready(),
]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return _stand_in.built(tmp_path_factory.mktemp("built"))


@pytest.fixture
def finished(built, tmp_path):
    return _stand_in.copied(built, tmp_path)


def test_the_finished_disk_passes(finished):
    _disk.assert_complete(finished)


@pytest.mark.parametrize(
    "member",
    ["root/.ssh/authorized_keys", "usr/bin/cryptsetup", "usr/bin/dropbear", "usr/bin/tor"],
)
def test_an_initramfs_that_lacks_a_part_of_the_unlock_is_refused(finished, member):
    _stand_in.take_out(finished.disk.boot / "initramfs-linux.img", member)
    assert _stand_in.refusal(finished) == f"initramfs-linux.img lacks {member}"


def test_an_initramfs_that_cannot_be_read_is_refused(finished):
    (finished.disk.boot / "initramfs-linux.img").write_text("cut off")
    assert _stand_in.refusal(finished).startswith("initramfs-linux.img cannot be read: ")


def test_an_initramfs_with_another_public_key_is_refused(finished):
    finished = replace(finished, public_key="ssh-ed25519 AAAA-of-somebody-else\n")
    assert "holds the key" in _stand_in.refusal(finished)


def test_a_saved_record_with_another_onion_address_is_refused(finished):
    other = f"{'b' * 56}.onion"
    refusal = _stand_in.refusal(replace(finished, saved_address=other))
    assert refusal.startswith("initramfs-linux.img answers at ")
    assert refusal.endswith(f"the saved record names {other!r}")


@pytest.mark.parametrize(
    ("folder", "name", "place"),
    [
        ("root", "etc/fstab", "etc/fstab"),
        ("root", "etc/crypttab", "etc/crypttab"),
        ("boot", "cmdline.txt", "the kernel command line"),
    ],
)
def test_a_wrong_uuid_is_refused(finished, folder, name, place):
    _stand_in.rewrite(
        getattr(finished.disk, folder) / name, finished.disk.luks_uuid, _stand_in.WRONG_UUID
    )
    refusal = _stand_in.refusal(finished)
    assert refusal.startswith(f"{place} names ")
    assert _stand_in.WRONG_UUID in refusal


def test_a_wrong_uuid_in_the_boot_script_is_refused(finished):
    arguments = " ".join(finished.disk.kernel_arguments())
    script = finished.disk.boot / "boot.scr"
    load = "load ${devtype} ${devnum}:${bootpart} ${ramdisk_addr_r} /initramfs-linux.img"
    script.write_text(f"setenv bootargs {arguments}\n{load}\n")
    _disk.assert_complete(finished)
    _stand_in.rewrite(script, finished.disk.luks_uuid, _stand_in.WRONG_UUID)
    assert _stand_in.refusal(finished).startswith("the kernel command line names ")


@pytest.mark.parametrize(
    ("second", "refusal"),
    [
        ("root=/dev/mmcblk0p2", "names /dev/mmcblk0p2, which is not on this disk"),
        ("root=179:2", "starts from cryptdevice="),
        ("cryptdevice=179:2:other", "starts from cryptdevice="),
    ],
)
def test_a_second_root_on_the_command_line_is_refused(finished, second, refusal):
    _stand_in.rewrite(finished.disk.boot / "cmdline.txt", "rootwait", f"rootwait {second}")
    assert _stand_in.refusal(finished).startswith(f"the kernel command line {refusal}")


@pytest.mark.parametrize(
    ("line", "loads"),
    [
        ("auto_initramfs=0", "no initramfs"),
        ("initramfs initramfs-other.img followkernel", "initramfs-other.img"),
    ],
)
def test_a_start_file_that_the_pi_does_not_load_is_refused(finished, line, loads):
    config = finished.disk.boot / "config.txt"
    _stand_in.rewrite(config, "initramfs initramfs-linux.img followkernel", line)
    refusal = f"a Pi 4 would not load initramfs-linux.img: config.txt loads {loads}"
    assert _stand_in.refusal(finished) == refusal


def test_a_kernel_without_an_initramfs_is_refused(finished):
    modules = finished.disk.root / "usr/lib/modules/6.1.0-second"
    modules.mkdir()
    (modules / "modules.builtin").touch()
    assert (
        _stand_in.refusal(finished) == "no initramfs belongs to the installed kernel 6.1.0-second"
    )


def test_a_host_key_of_the_image_is_refused(finished):
    kept = finished.disk.root / _artifacts.STOCK_HOST_KEY
    kept.write_text("stock host key of the image\n")
    assert _stand_in.refusal(finished).endswith(_artifacts.STOCK_HOST_KEY)


def test_a_pin_of_another_device_is_refused(finished):
    alias = hostkeys.host_key_alias(_answers.HOSTNAME)
    pinned = finished.known_hosts.read_text()
    other = hostkeys.replace_known_hosts(pinned, alias, ["ssh-rsa c29tZWJvZHkgZWxzZQ=="])
    finished.known_hosts.write_text(other)
    assert (
        _stand_in.refusal(finished)
        == "initramfs-linux.img does not hold the pinned host key ssh-rsa"
    )
