import errno
import os
from pathlib import Path

import pytest

from lim.core import luks
from lim.core.errors import LimError
from lim.storage import single_drive
from lim.storage.filesystem import Filesystem
from tests.unit.storage.conftest import FIRST_UUID, SECOND_UUID, SINGLE_UUID, btrfs_says
from tests.unit.storage.test_names import FIRST, ONE_LEFT
from tests.unit.storage.test_setup import RAID1_REPORT

pytestmark = pytest.mark.usefixtures("block_devices")

SECOND = FIRST.replace(FIRST_UUID, SECOND_UUID)
REFUSED = "nosuid,nodev"


@pytest.fixture
def opened(monkeypatch):
    disks: set[str] = set()
    monkeypatch.setattr(luks, "opens_with", lambda path, _key: path in disks)
    return disks


@pytest.fixture
def key(tmp_path):
    path = tmp_path / "disk.keyfile"
    path.write_text("secret")
    return path


def _mounted_with(fake_runner) -> str:
    ((_mount, _flag, options, *_rest),) = fake_runner.find("mount -o")
    return options


@pytest.fixture
def registered(registry, answers, key):
    (registry / "crypttab").write_text(f"data UUID={SINGLE_UUID} {key} luks\n")
    answers("sdb")


@pytest.mark.usefixtures("one_disk", "registered")
@pytest.mark.parametrize(
    ("disks", "line", "expected"),
    [
        ({"/dev/sdb1"}, "ro", "ro"),
        (set(), "ro", f"ro,{REFUSED}"),
        (set(), "defaults", REFUSED),
        (set(), "suid,dev", f"suid,dev,{REFUSED}"),
    ],
)
def test_only_a_disk_its_key_file_opens_gets_the_line_as_it_is(
    fake_runner, opened, disks, line, expected
):
    opened |= disks
    luks.FSTAB_PATH.write_text(f"/dev/mapper/data /data ext4 {line} 0 2\n")
    single_drive.mount()
    assert _mounted_with(fake_runner) == expected


@pytest.mark.usefixtures("one_disk", "registered")
def test_a_key_file_cryptsetup_cannot_test_mounts_and_proves_nothing(fake_runner):
    fake_runner.returncodes["--test-passphrase"] = 1
    luks.FSTAB_PATH.write_text("/dev/mapper/data /data ext4 ro 0 2\n")
    single_drive.mount()
    assert _mounted_with(fake_runner) == f"ro,{REFUSED}"


@pytest.mark.usefixtures("one_disk", "registered")
def test_a_key_file_on_a_share_that_does_not_answer_proves_nothing(
    fake_runner, opened, key, monkeypatch
):
    opened.add("/dev/sdb1")
    is_file = Path.is_file

    def look_up(path):
        if path == key:
            raise OSError(errno.EHOSTDOWN, os.strerror(errno.EHOSTDOWN))
        return is_file(path)

    monkeypatch.setattr(Path, "is_file", look_up)
    luks.FSTAB_PATH.write_text("/dev/mapper/data /data ext4 ro 0 2\n")
    single_drive.mount()
    assert _mounted_with(fake_runner) == f"ro,{REFUSED}"


@pytest.mark.usefixtures("one_disk", "registered")
def test_options_of_a_line_removed_meanwhile_are_not_used_as_they_are(
    fake_runner, opened, monkeypatch
):
    assert opened == set()
    luks.FSTAB_PATH.write_text("/dev/mapper/data /data ext4 suid 0 2\n")
    mount_options = Filesystem.mount_options

    def read_before_the_line_goes(volume):
        options = mount_options(volume)
        luks.FSTAB_PATH.write_text("")
        return options

    monkeypatch.setattr(Filesystem, "mount_options", read_before_the_line_goes)
    single_drive.mount()
    assert _mounted_with(fake_runner) == f"suid,{REFUSED}"


@pytest.fixture
def file_named_none_here(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "none").write_text("secret")


@pytest.mark.usefixtures("one_disk", "file_named_none_here")
@pytest.mark.parametrize("field", ["", "none", "-", "/no/such.keyfile"])
def test_a_line_without_a_key_file_mounts_and_proves_nothing(fake_runner, answers, opened, field):
    opened.add("/dev/sdb1")
    luks.CRYPTTAB_PATH.write_text(f"data UUID={SINGLE_UUID} {field}\n")
    luks.FSTAB_PATH.write_text("/dev/mapper/data /data ext4 ro 0 2\n")
    answers("sdb")
    single_drive.mount()
    assert _mounted_with(fake_runner) == f"ro,{REFUSED}"


@pytest.fixture
def raid1(registry, fake_runner, answers, key):
    lines = [f"encrypteddrive-{uuid} UUID={uuid} {key}\n" for uuid in (FIRST_UUID, SECOND_UUID)]
    (registry / "crypttab").write_text("".join(lines))
    (registry / "fstab").write_text("UUID=fs-uuid /data btrfs ro 0 2\n")
    fake_runner.success_by_fragment["isLuks /dev/sdb"] = True
    btrfs_says(fake_runner, RAID1_REPORT)
    fake_runner.outputs[f"-nrpso NAME,TYPE {SECOND}"] = f"{SECOND} crypt\n/dev/sdc disk"
    answers("sdb")


@pytest.mark.usefixtures("block_devices", "raid1")
@pytest.mark.parametrize(
    ("disks", "expected"),
    [
        ({"/dev/sdb", "/dev/sdc"}, "ro"),
        ({"/dev/sdb"}, f"ro,{REFUSED}"),
        ({"/dev/sdc"}, f"ro,{REFUSED}"),
    ],
)
def test_a_raid1_needs_the_proof_of_both_disks(fake_runner, opened, disks, expected):
    opened |= disks
    single_drive.mount()
    assert _mounted_with(fake_runner) == expected


@pytest.mark.usefixtures("block_devices", "raid1", "opened")
def test_the_degraded_command_for_an_unproven_disk_brings_no_root_programs(fake_runner):
    btrfs_says(fake_runner, ONE_LEFT)
    with pytest.raises(LimError, match=f"mount -o degraded,ro,{REFUSED} "):
        single_drive.mount()
