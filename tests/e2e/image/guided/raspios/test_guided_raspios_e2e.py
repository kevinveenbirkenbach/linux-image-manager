import json
import os
from pathlib import Path

import pytest

from lim.image.security import hostkeys
from tests.e2e.image import _answers, _blockdev, _prerequisites, _stage
from tests.e2e.image.guided import _guided_build, _leftovers, _opened_disk
from tests.e2e.image.guided.raspios import _boot_side as boot_side
from tests.e2e.image.guided.weekly import _stand_in
from tests.e2e.image.guided.weekly.checks import _disk, _systems
from tests.e2e.image.source import _artifacts
from tests.e2e.image.source import _raspios as raspios

pytestmark = [pytest.mark.e2e_root, _prerequisites.root_tools(), _prerequisites.raspberry_chroot()]

BOOT_SECTORS = 512 * 1024 * 1024 // _artifacts.SECTOR
W95_FAT32_LBA = "c"


@pytest.fixture(scope="module")
def finished(built, tmp_path_factory):
    with _opened_disk.opened(built.device, tmp_path_factory.mktemp("finished")) as opened:
        yield opened


@pytest.fixture
def copied(built, finished, tmp_path):
    whole = _disk.read(_systems.RASPIOS, built.bench.operator, finished, tmp_path)
    return _stand_in.copied(whole, tmp_path)


@pytest.fixture(params=raspios.KERNELS)
def kernel(request):
    return request.param


def test_the_disk_has_a_fat_boot_partition_and_an_encrypted_root(built):
    table = json.loads(_blockdev.value(["sfdisk", "--json", built.device]))["partitiontable"]
    boot, _root = table["partitions"]
    assert (boot["size"], boot["type"]) == (BOOT_SECTORS, W95_FAT32_LBA)
    header = json.loads(
        _blockdev.value(["cryptsetup", "luksDump", "--dump-json-metadata", f"{built.device}p2"])
    )
    [segment], [keyslot] = header["segments"].values(), header["keyslots"].values()
    assert segment["encryption"] == "aes-xts-plain64"
    assert keyslot["key_size"] == 64
    assert keyslot["af"]["hash"] == "sha512"
    assert keyslot["kdf"]["memory"] <= int(_stage.LUKS_MEMORY_COST)


def test_every_table_names_the_new_partitions(finished):
    boot_side.assert_found_by_new_uuids(finished)


def test_the_image_keeps_its_own_name_servers(finished):
    shipped = raspios.RASPIOS / "system/etc/resolv.conf"
    assert (finished.root / "etc/resolv.conf").read_text() == shipped.read_text()


def test_only_root_reads_the_boot_partition(finished):
    [boot] = [fields for fields in finished.table("fstab") if fields[1] == "/boot/firmware"]
    assert {"fmask=0177", "dmask=0077"} <= set(boot[3].split(","))


def test_the_host_keys_of_the_image_are_replaced_for_good(built, finished):
    keys = [(finished.root / key) for key in raspios.STOCK_KEYS]
    for key in keys:
        assert raspios.STOCK_KEY not in (key.read_text(), Path(f"{key}.pub").read_text())
    masked = finished.root / "etc/systemd/system" / raspios.REGENERATE_UNIT
    assert masked.readlink() == Path("/dev/null")
    pinned = boot_side.trust_of(built.bench.home).pins[
        hostkeys.system_host_key_alias(_answers.HOSTNAME)
    ]
    assert {boot_side.public_part(Path(f"{key}.pub").read_text()) for key in keys} == pinned


def test_the_initramfs_of_every_kernel_can_be_unlocked(built, finished, kernel, tmp_path):
    initramfs = boot_side.unpacked(finished, kernel, tmp_path)
    boot_side.assert_opens_the_disk(initramfs, kernel, finished)
    boot_side.assert_answers_as(initramfs, boot_side.trust_of(built.bench.home))
    assert boot_side.authorized_keys(initramfs) == _guided_build.PUBLIC_KEY


def test_the_firmware_starts_the_initramfs_of_every_kernel(finished, kernel):
    boot_side.assert_started_by_the_firmware(finished, kernel)


def test_only_root_reads_the_onion_key_in_the_initramfs(finished, kernel):
    assert boot_side.initramfs_of(finished, kernel).stat().st_mode & 0o077 == 0


def test_every_initramfs_is_built_once(finished):
    built = (finished.root / raspios.BUILD_LOG).read_text().split()
    assert sorted(built) == sorted(raspios.KERNELS)


def test_the_record_leads_to_this_disk(built, finished):
    _guided_build.assert_unlock_target_saved(built.bench.operator, finished.luks_uuid)
    record = boot_side.trust_of(built.bench.home).record
    assert record["unlock_command"] == "cryptroot-unlock"
    assert record["hostname"] == _answers.HOSTNAME
    assert record["key"] == str(built.bench.world.workdir / "id_ed25519")


@_prerequisites.ssh_client()
def test_ssh_of_the_operator_knows_the_onion_address(built):
    operator, home = built.bench.operator, built.bench.home
    config = home / hostkeys.SSH_CONFIG_SUBPATH
    alias = hostkeys.host_key_alias(_answers.HOSTNAME)
    options = [str(config), "-G", alias]
    settings = _blockdev.value(["ssh", "-F", *options]).splitlines()
    record = boot_side.trust_of(home).record
    assert f"hostname {record['target']}" in settings
    assert "user root" in settings
    assert f"identityfile {record['key']}" in settings
    assert f"userknownhostsfile {hostkeys.known_hosts_path(home)}" in settings
    boot_side.assert_saved_files_belong_to(operator, home)


def test_the_first_user_becomes_the_login_user(finished):
    home = boot_side.account(finished, "passwd", _answers.LOGIN_USER)[5]
    assert home == f"/home/{_answers.LOGIN_USER}"
    assert "\npi:" not in (finished.root / "etc/passwd").read_text()
    assert [path.name for path in (finished.root / "home").iterdir()] == [_answers.LOGIN_USER]
    keys = finished.root / home.lstrip("/") / ".ssh/authorized_keys"
    assert keys.read_text() == _guided_build.PUBLIC_KEY
    assert (keys.stat().st_uid, keys.stat().st_mode & 0o777) == (raspios.FIRST_USER_ID, 0o600)
    profile = (finished.root / home.lstrip("/") / ".profile").stat()
    assert (profile.st_uid, profile.st_gid) == (raspios.FIRST_USER_ID, raspios.FIRST_USER_ID)


def test_the_login_user_has_the_password_and_root_has_none(finished):
    boot_side.assert_has_password(finished, _answers.LOGIN_USER, _answers.LOGIN_PHRASE)
    assert boot_side.account(finished, "shadow", "root")[1].startswith("!")


def test_ssh_takes_only_the_key_and_sudo_the_password(finished):
    settings = (finished.root / "etc/ssh/sshd_config").read_text().splitlines()
    first = next(line for line in settings if line.startswith("PasswordAuthentication"))
    assert first == "PasswordAuthentication no"
    sudoers = finished.root / "etc/sudoers.d/lim-login-user"
    assert sudoers.read_text() == f"{_answers.LOGIN_USER} ALL=(ALL:ALL) ALL\n"
    assert sudoers.stat().st_mode & 0o777 == 0o440
    assert (finished.boot / "ssh").is_file()
    assert (finished.root / "etc/hostname").read_text().strip() == _answers.HOSTNAME


def test_the_files_of_the_image_keep_their_attributes(finished):
    first, second = (finished.root / name for name in raspios.HARD_LINKS)
    assert first.stat().st_ino == second.stat().st_ino
    ping, journal = finished.root / raspios.PING, finished.root / raspios.JOURNAL
    assert os.getxattr(ping, raspios.CAPABILITY) == raspios.PING_CAPABILITY
    assert os.getxattr(journal, raspios.ACL) == raspios.JOURNAL_ACL


def test_the_weekly_check_accepts_this_disk(copied):
    assert copied.shipped_keys
    _disk.assert_complete(copied)


@pytest.mark.parametrize("image", ["initramfs8", "initramfs_2712"])
@pytest.mark.parametrize("member", ["cryptroot/crypttab", "usr/sbin/dropbear"])
def test_the_weekly_check_refuses_an_initramfs_that_lacks_a_part(copied, image, member):
    _stand_in.take_out(copied.disk.boot / image, member)
    assert _stand_in.refusal(copied) == f"{image} lacks {member}"


@pytest.mark.parametrize(
    ("folder", "name", "place"),
    [
        ("root", "etc/fstab", "etc/fstab"),
        ("root", "etc/crypttab", "etc/crypttab"),
        ("boot", "cmdline.txt", "the kernel command line"),
    ],
)
def test_the_weekly_check_refuses_a_wrong_uuid(copied, folder, name, place):
    own = copied.disk.luks_uuid
    _stand_in.rewrite(getattr(copied.disk, folder) / name, own, _stand_in.WRONG_UUID)
    assert _stand_in.refusal(copied).startswith(f"{place} names ")


def test_the_weekly_check_refuses_a_host_key_of_the_image(copied):
    kept = raspios.STOCK_KEYS[0]
    (copied.disk.root / kept).write_text(raspios.STOCK_KEY)
    assert _stand_in.refusal(copied).endswith(kept)


@pytest.mark.parametrize("kind", ["ecdsa-sha2-nistp256", "ssh-ed25519", "ssh-rsa"])
def test_the_weekly_check_refuses_the_pin_of_another_device(copied, kind):
    lines = copied.known_hosts.read_text().splitlines()
    alias = hostkeys.host_key_alias(_answers.HOSTNAME)
    [pin] = [line for line in lines if line.startswith(f"{alias} {kind} ")]
    _stand_in.rewrite(copied.known_hosts, pin, f"{pin[:-4]}AAA=")
    lacking = f"does not hold the pinned host key {kind}"
    assert _stand_in.refusal(copied) == f"initramfs_2712 {lacking}"


def test_nothing_of_the_build_stays_in_the_image(finished):
    for name in ("run", "tmp", "var/tmp"):
        assert list((finished.root / name).iterdir()) == []
    settings = (finished.root / "etc/ssh").glob("sshd_config*")
    assert [path.name for path in settings] == ["sshd_config"]


def test_nothing_of_the_build_stays_on_the_machine(built):
    assert _leftovers.folders() == built.left_before
    raw = built.bench.images / Path(built.bench.world.disk_image).stem
    assert raw.is_file()
    assert _blockdev.loops_on(raw) == []
