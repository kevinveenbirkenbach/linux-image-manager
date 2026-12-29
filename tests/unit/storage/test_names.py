import pytest

from lim.core import luks
from lim.core.device import Device
from lim.core.errors import LimError
from lim.image import backup
from lim.storage import common, filesystem, lock, raid1, single_drive
from lim.storage.undo import Undo
from tests.unit.storage.conftest import (
    FIRST_UUID,
    NO_SUID,
    SECOND_UUID,
    SINGLE_UUID,
    btrfs_says,
)
from tests.unit.storage.test_setup import RAID1_REPORT

pytestmark = pytest.mark.usefixtures("block_devices")

FIRST = f"/dev/mapper/encrypteddrive-{FIRST_UUID}"
SECOND = f"/dev/mapper/encrypteddrive-{SECOND_UUID}"
OPEN_ONE = "/dev/mapper/open-one"
MOUNTED = f"""{{"filesystems": [
    {{"source": null, "target": "/proc", "fstype": "proc"}},
    {{"source": "{OPEN_ONE}", "target": "/media/my data", "fstype": "ext4"}},
    {{"source": "/dev/mapper/the-original", "target": "/home", "fstype": "ext4"}},
    {{"source": "{OPEN_ONE}", "target": "/home/guest/a", "fstype": "ecryptfs"}},
    {{"source": "{OPEN_ONE}", "target": "/home/guest/b", "fstype": "fuse.pretends"}},
    {{"source": "{OPEN_ONE}", "target": "/media/my data/.snapshots", "fstype": "ext4"}}
]}}"""
ONE_LEFT = f"""\
warning, device 2 is missing
Label: none  uuid: fs-uuid
\tTotal devices 2 FS bytes used 144.00KiB
\tdevid    1 size 484.00MiB used 120.38MiB path {FIRST}
\t*** Some devices missing
"""


@pytest.mark.usefixtures("one_disk")
@pytest.mark.parametrize("typed", ["sdb", "/dev/sdb", "{by_id}/usb-stick"])
def test_every_way_to_name_a_disk_selects_its_kernel_name(answers, tmp_path, typed):
    (tmp_path / "usb-stick").symlink_to("/dev/sdb")
    answers(typed.format(by_id=tmp_path))
    assert common.select_storage_target().device == Device("sdb")


@pytest.mark.usefixtures("one_disk")
def test_all_names_come_from_the_disk_and_none_from_its_device_name(answers, media):
    answers("sdb")
    target = common.select_storage_target()
    assert target.luks_path == "/dev/sdb1"
    assert target.mapper_path == f"/dev/mapper/encrypteddrive-{SINGLE_UUID}"
    assert target.mount_path == str(media / f"encrypteddrive-{SINGLE_UUID}")


@pytest.mark.usefixtures("one_disk")
def test_a_registered_disk_keeps_the_name_of_its_line(answers):
    luks.CRYPTTAB_PATH.write_text(f"encrypteddrive-sda UUID={SINGLE_UUID} /key luks\n")
    answers("sdb")
    assert common.select_storage_target().mapper_name == "encrypteddrive-sda"


def test_a_disk_without_luks_is_refused(answers):
    answers("sdb")
    with pytest.raises(LimError, match="holds no encrypted volume"):
        common.select_storage_target()


@pytest.mark.usefixtures("one_disk", "no_plan")
def test_mount_asks_only_for_the_device_and_makes_the_folder(fake_runner, answers, media):
    answers("sdb")
    single_drive.mount()
    folder = str(media / f"encrypteddrive-{SINGLE_UUID}")
    made = fake_runner.commands().index(["mkdir", "-p", folder])
    mounted = fake_runner.commands().index(
        ["mount", *NO_SUID, f"/dev/mapper/encrypteddrive-{SINGLE_UUID}", folder]
    )
    assert made < mounted


@pytest.mark.usefixtures("one_disk")
@pytest.mark.parametrize("driver", ["ext4", "ntfs3", "fuseblk"])
def test_mount_leaves_a_mounted_disk_alone(fake_runner, answers, capsys, driver):
    fake_runner.outputs["NAME,TYPE /dev/sdb1"] = f"/dev/sdb1 part\n{OPEN_ONE} crypt"
    fake_runner.outputs["findmnt -vlJo"] = MOUNTED.replace("ext4", driver)
    answers("sdb")
    single_drive.mount()
    said = capsys.readouterr().out
    assert "Already mounted on /media/my data, /media/my data/.snapshots." in said
    assert fake_runner.find("luksOpen") == fake_runner.find("mount -o") == []


@pytest.mark.usefixtures("one_disk")
def test_mount_refuses_a_folder_that_carries_another_volume(fake_runner, answers):
    fake_runner.success_by_fragment["mountpoint"] = True
    answers("sdb")
    with pytest.raises(LimError, match="Another volume is mounted"):
        single_drive.mount()
    assert fake_runner.find("umount") == []


@pytest.mark.usefixtures("one_disk")
def test_mount_uses_the_registered_folder_of_a_disk_open_under_another_name(
    fake_runner, answers, media
):
    fake_runner.outputs["NAME,TYPE /dev/sdb1"] = "/dev/sdb1 part\n/dev/mapper/luks-desktop crypt"
    answers("sdb")
    single_drive.mount()
    folder = str(media / f"encrypteddrive-{SINGLE_UUID}")
    mounted = ["mount", *NO_SUID, "/dev/mapper/luks-desktop", folder]
    assert fake_runner.find("mount -o") == [mounted]


def test_mount_names_the_command_for_a_raid1_with_one_disk(fake_runner, answers, media):
    fake_runner.success_by_fragment["isLuks /dev/sdb"] = True
    btrfs_says(fake_runner, ONE_LEFT)
    answers("sdb")
    folder = media / "encrypteddrive-fs-uuid"
    command = f"mount -o degraded,nosuid,nodev {FIRST} {folder}"
    with pytest.raises(LimError, match=f'run "{command}"'):
        single_drive.mount()
    assert fake_runner.find("luksClose") == fake_runner.find("mount", str(folder), FIRST) == []


@pytest.mark.usefixtures("one_disk")
@pytest.mark.parametrize("usage", ["filesystem", "raid"])
def test_umount_closes_what_is_open_whatever_its_name_is(fake_runner, answers, usage):
    fake_runner.outputs["blkid -p -s USAGE"] = usage
    fake_runner.outputs["NAME,TYPE /dev/sdb1"] = f"/dev/sdb1 part\n{OPEN_ONE} crypt"
    fake_runner.outputs["findmnt -vlJo"] = MOUNTED
    fake_runner.success_by_fragment["status open-one"] = True
    answers("sdb")
    single_drive.umount()
    assert fake_runner.find("umount") == [
        ["umount", "/media/my data/.snapshots"],
        ["umount", "/media/my data"],
    ]
    assert fake_runner.find("luksClose") == [["cryptsetup", "luksClose", "open-one"]]


@pytest.mark.usefixtures("one_disk")
def test_umount_needs_no_label_of_the_file_system(fake_runner, answers):
    fake_runner.outputs["NAME,TYPE /dev/sdb1"] = f"/dev/sdb1 part\n{OPEN_ONE} crypt"
    answers("sdb")
    single_drive.umount()
    assert fake_runner.find("LABEL") == []


def test_umount_closes_the_chosen_disk_last_so_that_it_can_be_taken_up_again(fake_runner, answers):
    fake_runner.success_by_fragment["isLuks /dev/sdb"] = True
    fake_runner.success_by_fragment["status encrypteddrive"] = True
    fake_runner.outputs["NAME,TYPE /dev/sdb"] = f"/dev/sdb disk\n{FIRST} crypt"
    btrfs_says(fake_runner, RAID1_REPORT)
    answers("sdb")
    single_drive.umount()
    closed = [cmd[-1] for cmd in fake_runner.find("luksClose")]
    assert closed == [f"encrypteddrive-{uuid}" for uuid in (SECOND_UUID, FIRST_UUID)]


@pytest.mark.parametrize(("stuck", "open_too"), [(SECOND, FIRST), (FIRST, None)])
def test_umount_names_every_disk_of_a_raid1_that_stays_open(fake_runner, answers, stuck, open_too):
    fake_runner.success_by_fragment["isLuks /dev/sdb"] = True
    fake_runner.success_by_fragment["status encrypteddrive"] = True
    fake_runner.outputs["NAME,TYPE /dev/sdb"] = f"/dev/sdb disk\n{FIRST} crypt"
    fake_runner.failures.add(f"luksClose {stuck.removeprefix('/dev/mapper/')}")
    btrfs_says(fake_runner, RAID1_REPORT)
    answers("sdb")
    with pytest.raises(LimError, match=f"^{stuck} stays open") as failure:
        single_drive.umount()
    named = [path for path in (SECOND, FIRST) if path in str(failure.value)]
    assert named == [path for path in (stuck, open_too) if path]
    assert ("unplug none of its disks" in str(failure.value)) == (open_too is not None)


@pytest.mark.usefixtures("one_disk")
def test_umount_of_a_closed_disk_changes_nothing(fake_runner, answers):
    answers("sdb")
    single_drive.umount()
    assert fake_runner.find("umount") == fake_runner.find("luksClose") == []


def test_a_raid1_is_named_after_its_file_system_and_found_by_older_lines(fake_runner, media):
    btrfs_says(fake_runner, RAID1_REPORT)
    volume = filesystem.inspect(FIRST)
    assert volume.complete
    assert volume.sources()[0] == "UUID=fs-uuid"
    assert volume.mount_path() == str(media / "encrypteddrive-fs-uuid")
    luks.FSTAB_PATH.write_text(f"{FIRST} /media/my\\040data btrfs defaults 0 2\n")
    assert volume.mount_path() == "/media/my data"


def test_a_label_on_a_foreign_disk_names_no_other_disk(fake_runner):
    label = "x'  uuid: fs-uuid\n\tTotal devices 1\n\tdevid 1 size 1 used 1 path /dev/mapper/home\n"
    btrfs_says(fake_runner, RAID1_REPORT.replace("Label: none", f"Label: '{label}'"))
    assert "/dev/mapper/home" in fake_runner.outputs["filesystem show"]
    volume = filesystem.inspect(FIRST)
    assert volume.paths == (FIRST, FIRST.replace(FIRST_UUID, SECOND_UUID))
    assert volume.total == 2


def test_a_btrfs_that_does_not_name_its_disks_is_no_single_disk(fake_runner):
    assert filesystem.inspect(FIRST).total == 1
    fake_runner.outputs["blkid -p -s TYPE"] = "btrfs"
    with pytest.raises(LimError, match="does not say which disks"):
        filesystem.inspect(FIRST)


@pytest.mark.parametrize(
    "command",
    [
        single_drive.setup,
        single_drive.mount,
        single_drive.umount,
        single_drive.mount_on_boot,
        raid1.setup,
        raid1.mount_on_boot,
        backup.run_backup,
        backup.run_restore,
    ],
)
@pytest.mark.usefixtures("answers")
def test_a_second_lim_is_kept_away_and_the_next_one_is_not(fake_runner, command):
    with lock.one_at_a_time(), pytest.raises(LimError, match="Another lim is working"):
        command()
    assert fake_runner.commands() == []
    with pytest.raises(AssertionError, match="No scripted answer left"):
        command()


@pytest.mark.usefixtures("fake_runner")
def test_undo_removes_every_new_folder_and_no_older_one(tmp_path):
    undo = Undo()
    common.make_mount_folder(str(tmp_path), undo)
    common.make_mount_folder(str(tmp_path / "media/disk"), undo)
    (tmp_path / "media/disk").mkdir(parents=True)
    assert undo.run() == []
    assert tmp_path.is_dir()
    assert list(tmp_path.glob("media")) == []
