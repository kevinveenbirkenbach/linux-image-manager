from pathlib import Path

import pytest

from lim.core import luks
from lim.core.errors import LimError
from lim.storage import single_drive, tables
from tests.unit.storage.conftest import (
    FIRST_UUID,
    NO_SUID,
    SECOND_UUID,
    SINGLE_UUID,
    btrfs_says,
)
from tests.unit.storage.test_names import FIRST, ONE_LEFT
from tests.unit.storage.test_setup import RAID1_REPORT

pytestmark = pytest.mark.usefixtures("block_devices", "keys_that_open")

OWN = f"encrypteddrive-{SINGLE_UUID}"
SECOND = FIRST.replace(FIRST_UUID, SECOND_UUID)
SOURCES = [
    "UUID=fs-uuid",
    'UUID="fs-uuid"',
    "{links}/by-uuid/fs-uuid",
    "{links}/by-id/my\\040link",
]
OTHER_SPELLINGS = [
    f'UUID="{SINGLE_UUID}"',
    f"{{links}}/by-uuid/{SINGLE_UUID}",
    "PARTUUID=part",
    "{links}/by-partuuid/part",
    "{links}/by-id/usb",
]
NO_PROOF = [
    "data /dev/sdb1 /key luks",
    f"data {{links}}/by-uuid/{FIRST_UUID} /key luks",
    f"swap UUID={SINGLE_UUID} /dev/urandom swap",
    f"tmp UUID={SINGLE_UUID} /dev/urandom tmp=ext4",
]
BY_LABEL = [
    "LABEL=Kevin's\\040disk",
    'LABEL="Kevin\'s\\040disk"',
    "{links}/by-label/Kevin's\\x20disk",
]


@pytest.mark.usefixtures("one_disk")
@pytest.mark.parametrize("source", SOURCES)
def test_mount_uses_the_options_of_the_registered_line(fake_runner, answers, disk_link, source):
    disk_link("by-id/my link", "/dev/mapper/data")
    luks.CRYPTTAB_PATH.write_text(f"data UUID={SINGLE_UUID} /key luks\n")
    source = source.format(links=tables.DISK_LINKS)
    luks.FSTAB_PATH.write_text(f"{source} /data btrfs defaults,nofail,subvol=@data,ro 0 2\n")
    answers("sdb")
    single_drive.mount()
    options = ["-o", "subvol=@data,ro"]
    assert fake_runner.find("mount -o") == [["mount", *options, "/dev/mapper/data", "/data"]]


@pytest.mark.usefixtures("one_disk")
@pytest.mark.parametrize("source", ["UUID=fs-uuid", "/dev/mapper/data"])
@pytest.mark.parametrize("disk", OTHER_SPELLINGS)
def test_a_disk_crypttab_names_in_another_way_keeps_its_line(
    fake_runner, answers, disk_link, disk, source
):
    disk_link("by-partuuid/part", "/dev/sdb1")
    disk_link("by-id/usb", "/dev/sdb1")
    disk = disk.format(links=tables.DISK_LINKS)
    luks.CRYPTTAB_PATH.write_text(f"data {disk} /key luks\n")
    luks.FSTAB_PATH.write_text(f"{source} /data ext4 ro 0 2\n")
    answers("sdb")
    single_drive.mount()
    assert fake_runner.find("mount -o") == [["mount", "-o", "ro", "/dev/mapper/data", "/data"]]


@pytest.mark.usefixtures("one_disk")
def test_the_uuid_of_the_disk_goes_before_a_partition_uuid_two_disks_share(
    fake_runner, answers, disk_link
):
    disk_link("by-partuuid/part", "/dev/sdb1")
    luks.CRYPTTAB_PATH.write_text(
        f"other PARTUUID=part /other luks\ndata UUID={SINGLE_UUID} /key luks\n"
    )
    luks.FSTAB_PATH.write_text(
        "/dev/mapper/other /other ext4 defaults 0 2\n/dev/mapper/data /data ext4 ro 0 2\n"
    )
    answers("sdb")
    single_drive.mount()
    assert fake_runner.find("mount -o") == [["mount", "-o", "ro", "/dev/mapper/data", "/data"]]


@pytest.mark.usefixtures("one_disk")
def test_the_line_with_the_name_of_the_disk_goes_before_one_its_copy_shares(fake_runner, answers):
    luks.FSTAB_PATH.write_text(
        f"UUID=fs-uuid /copy ext4 defaults 0 2\n/dev/mapper/{OWN} /data ext4 ro 0 2\n"
    )
    answers("sdb")
    single_drive.mount()
    options = ["-o", "ro,nosuid,nodev"]
    assert fake_runner.find("mount -o") == [["mount", *options, f"/dev/mapper/{OWN}", "/data"]]


@pytest.mark.usefixtures("one_disk")
def test_a_line_by_the_link_of_another_disk_is_not_used(fake_runner, answers, disk_link, media):
    disk_link("by-id/other", "/dev/mapper/other")
    luks.CRYPTTAB_PATH.write_text(f"{OWN} UUID={SINGLE_UUID} /key luks\n")
    luks.FSTAB_PATH.write_text(f"{tables.DISK_LINKS}/by-id/other /other ext4 defaults 0 2\n")
    answers("sdb")
    single_drive.mount()
    own = ["mount", *NO_SUID, f"/dev/mapper/{OWN}", str(media / OWN)]
    assert fake_runner.find("mount -o") == [own]


@pytest.mark.usefixtures("one_disk")
@pytest.mark.parametrize("source", SOURCES)
def test_an_unknown_disk_never_gets_the_folder_of_a_registered_one(
    fake_runner, answers, capsys, disk_link, source
):
    disk_link("by-id/my link", f"/dev/mapper/{OWN}")
    luks.CRYPTTAB_PATH.write_text(f"data UUID={FIRST_UUID} /key luks\n")
    source = source.format(links=tables.DISK_LINKS)
    luks.FSTAB_PATH.write_text(f"{source} /data btrfs defaults 0 2\n")
    answers("sdb")
    single_drive.mount()
    ((*mounted, folder),) = fake_runner.find("mount -o")
    assert [*mounted, Path(folder).name] == ["mount", *NO_SUID, f"/dev/mapper/{OWN}", OWN]
    assert "does not know every disk of it" in capsys.readouterr().out


@pytest.mark.usefixtures("one_disk")
@pytest.mark.parametrize("line", NO_PROOF)
def test_a_line_that_may_mean_another_disk_does_not_register_this_one(
    fake_runner, answers, disk_link, media, line
):
    disk_link(f"by-uuid/{FIRST_UUID}", "/dev/sdb1")
    luks.CRYPTTAB_PATH.write_text(f"{line.format(links=tables.DISK_LINKS)}\n")
    luks.FSTAB_PATH.write_text("UUID=fs-uuid /data ext4 ro 0 2\n")
    answers("sdb")
    single_drive.mount()
    own = ["mount", *NO_SUID, f"/dev/mapper/{OWN}", str(media / OWN)]
    assert fake_runner.find("mount -o") == [own]


@pytest.fixture(params=BY_LABEL)
def line_by_label(request, fake_runner):
    fake_runner.outputs["blkid -p -s LABEL"] = "Kevin's disk"
    line = f"{request.param.format(links=tables.DISK_LINKS)} /data btrfs defaults 0 2"
    luks.FSTAB_PATH.write_text(f"{line}\n")
    return line


@pytest.mark.usefixtures("one_disk")
def test_mount_names_a_line_by_label_and_does_not_use_it(
    fake_runner, answers, capsys, media, line_by_label
):
    luks.CRYPTTAB_PATH.write_text(f"{OWN} UUID={SINGLE_UUID} /key luks\n")
    answers("sdb")
    single_drive.mount()
    own = ["mount", *NO_SUID, f"/dev/mapper/{OWN}", str(media / OWN)]
    assert fake_runner.find("mount -o") == [own]
    said = capsys.readouterr().out
    assert "write UUID=fs-uuid as its first field" in said
    assert line_by_label in said


@pytest.mark.usefixtures("one_disk")
def test_a_line_by_label_stops_the_registration_and_stays(answers, line_by_label):
    answers("sdb")
    with pytest.raises(LimError, match="by the label this disk has") as refused:
        single_drive.mount_on_boot()
    assert line_by_label in str(refused.value)
    assert luks.FSTAB_PATH.read_text() == f"{line_by_label}\n"
    assert not luks.CRYPTTAB_PATH.exists()
    assert list(luks.LUKS_KEY_DIRECTORY.iterdir()) == []


@pytest.mark.usefixtures("one_disk")
def test_a_disk_with_a_line_of_its_own_is_registered_beside_a_line_by_label(answers, line_by_label):
    luks.FSTAB_PATH.write_text(f"{line_by_label}\nUUID=fs-uuid /own ext4 defaults 0 2\n")
    answers("sdb")
    single_drive.mount_on_boot()
    own = f"UUID=fs-uuid /own ext4 defaults,{tables.SURVIVES_FSTAB} 0 2"
    assert luks.FSTAB_PATH.read_text() == f"{line_by_label}\n{own}\n"


@pytest.fixture
def raid1(fake_runner, answers):
    fake_runner.success_by_fragment["isLuks /dev/sdb"] = True
    btrfs_says(fake_runner, RAID1_REPORT)
    fake_runner.outputs[f"-nrpso NAME,TYPE {SECOND}"] = f"{SECOND} crypt\n/dev/sdc disk"
    answers("sdb")


@pytest.mark.usefixtures("block_devices", "raid1")
@pytest.mark.parametrize("known", [SINGLE_UUID, FIRST_UUID, SECOND_UUID])
@pytest.mark.parametrize("source", ["UUID=fs-uuid", SECOND])
def test_a_raid1_with_an_unknown_disk_never_gets_the_folder_of_a_line(
    fake_runner, media, known, source
):
    luks.CRYPTTAB_PATH.write_text(f"encrypteddrive-{known} UUID={known} /key luks\n")
    luks.FSTAB_PATH.write_text(f"{source} {media / 'encrypteddrive-fs-uuid'} btrfs ro 0 2\n")
    single_drive.mount()
    own = ["mount", *NO_SUID, FIRST, str(media / Path(FIRST).name)]
    assert fake_runner.find("mount -o") == [own]


@pytest.mark.usefixtures("block_devices", "raid1")
def test_a_raid1_with_an_unknown_disk_is_not_mounted_on_the_folder_of_the_known_one(
    fake_runner, media
):
    luks.CRYPTTAB_PATH.write_text(f"encrypteddrive-{FIRST_UUID} UUID={FIRST_UUID} /key luks\n")
    luks.FSTAB_PATH.write_text(f"{FIRST} {media / Path(FIRST).name}/ btrfs ro 0 2\n")
    with pytest.raises(LimError, match="does not know every disk of it"):
        single_drive.mount()
    assert fake_runner.find("mount -o") == []


@pytest.mark.usefixtures("block_devices", "raid1")
def test_an_older_raid1_keeps_its_line_when_a_disk_is_open_under_another_name(fake_runner):
    by_hand = "/dev/mapper/by-hand"
    report = RAID1_REPORT.replace(FIRST, "/dev/mapper/old-a").replace(SECOND, by_hand)
    btrfs_says(fake_runner, report)
    fake_runner.outputs[f"-nrpso TYPE {by_hand}"] = "crypt\ndisk"
    fake_runner.outputs[f"-nrpso NAME,TYPE {by_hand}"] = f"{by_hand} crypt\n/dev/sdc disk"
    luks.CRYPTTAB_PATH.write_text(f"old-a UUID={FIRST_UUID} /a\nold-b UUID={SECOND_UUID} /b\n")
    luks.FSTAB_PATH.write_text("/dev/mapper/old-b /data btrfs ro 0 2\n")
    single_drive.mount()
    assert fake_runner.find("mount -o") == [["mount", "-o", "ro", "/dev/mapper/old-a", "/data"]]


@pytest.mark.usefixtures("block_devices", "raid1")
def test_a_raid1_with_two_registered_disks_uses_its_line(fake_runner):
    lines = [f"encrypteddrive-{uuid} UUID={uuid} /{uuid}\n" for uuid in (FIRST_UUID, SECOND_UUID)]
    luks.CRYPTTAB_PATH.write_text("".join(lines))
    luks.FSTAB_PATH.write_text("UUID=fs-uuid /data btrfs ro 0 2\n")
    single_drive.mount()
    assert fake_runner.find("mount -o") == [["mount", "-o", "ro", FIRST, "/data"]]


def test_the_degraded_command_keeps_the_options_of_the_registered_line(fake_runner, answers):
    luks.CRYPTTAB_PATH.write_text(f"encrypteddrive-{FIRST_UUID} UUID={FIRST_UUID} /key luks\n")
    luks.FSTAB_PATH.write_text("UUID=fs-uuid /data btrfs subvol=@data 0 2\n")
    fake_runner.success_by_fragment["isLuks /dev/sdb"] = True
    btrfs_says(fake_runner, ONE_LEFT)
    answers("sdb")
    with pytest.raises(LimError, match="mount -o degraded,subvol=@data "):
        single_drive.mount()
