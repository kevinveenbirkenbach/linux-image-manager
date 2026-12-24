import pytest

from lim.core import luks
from lim.core.errors import LimError
from lim.storage import filesystem, single_drive
from tests.unit.storage.conftest import FIRST_UUID, SECOND_UUID
from tests.unit.storage.test_names import FIRST, MOUNTED, OPEN_ONE
from tests.unit.storage.test_setup import RAID1_REPORT

pytestmark = pytest.mark.usefixtures("block_devices")

ORIGINAL = "/dev/mapper/the-original"
SECOND = FIRST.replace(FIRST_UUID, SECOND_UUID)
ORIGINAL_LINES = f"\tdevid    1 size 1.00GiB used 1.00MiB path {ORIGINAL}\n"
CHOSEN_LINE = f"\tdevid    1 size 1.00GiB used 1.00MiB path {OPEN_ONE}\n"
MOUNTED_BTRFS = MOUNTED.replace("ext4", "btrfs")


def _report(total: int, lines: str) -> str:
    return f"Label: none  uuid: fs-uuid\n\tTotal devices {total} FS bytes used 1.00KiB\n{lines}"


@pytest.fixture
def chosen(fake_runner, answers, one_disk):
    fake_runner.outputs["NAME,TYPE /dev/sdb1"] = f"/dev/sdb1 part\n{OPEN_ONE} crypt"
    fake_runner.outputs["findmnt -vlJo"] = MOUNTED_BTRFS.replace(
        f'"{OPEN_ONE}"', '"/dev/mapper/another-disk"'
    )
    fake_runner.success_by_fragment["status"] = True
    answers("sdb")


COPIED = _report(1, ORIGINAL_LINES)
SAME_UUID = _report(1, ORIGINAL_LINES + CHOSEN_LINE)
SECOND_HALF = _report(2, CHOSEN_LINE + ORIGINAL_LINES.replace("devid    1", "devid    2"))


@pytest.fixture(
    params=[
        COPIED,
        SAME_UUID,
        _report(2, ORIGINAL_LINES + CHOSEN_LINE.replace("devid    1", "devid    2")),
    ],
    ids=["copied", "made-with-the-same-uuid", "claims-to-be-the-second-disk"],
)
def twin(request, fake_runner, mounted_volume, chosen):
    fake_runner.outputs["filesystem show"] = request.param
    mounted_volume(ORIGINAL, total=1)


@pytest.mark.usefixtures("twin")
def test_umount_of_a_twin_closes_the_twin_and_never_the_original(fake_runner):
    single_drive.umount()
    assert fake_runner.find("umount") == []
    assert fake_runner.find("luksClose") == [["cryptsetup", "luksClose", "open-one"]]


@pytest.mark.usefixtures("twin")
@pytest.mark.parametrize("command", [single_drive.mount, single_drive.mount_on_boot])
def test_a_twin_is_neither_mounted_nor_registered_beside_the_original(fake_runner, command):
    with pytest.raises(LimError, match=f"no part of the volume on {ORIGINAL}, .*lim --type umount"):
        command()
    assert fake_runner.find("mount -o") == fake_runner.find("luksClose") == []
    assert not luks.FSTAB_PATH.exists()


@pytest.mark.parametrize(
    ("report", "stranger"),
    [
        (COPIED, ORIGINAL),
        (SAME_UUID, ORIGINAL),
        (SECOND_HALF.replace(ORIGINAL, "/dev/sdc"), "/dev/sdc"),
        (SECOND_HALF.replace(ORIGINAL, "/dev/mapper/group-volume"), "/dev/mapper/group-volume"),
    ],
)
def test_a_stranger_is_told_apart_while_nothing_is_mounted(fake_runner, report, stranger):
    fake_runner.outputs["filesystem show"] = report
    volume = filesystem.inspect(OPEN_ONE)
    assert volume.paths == (OPEN_ONE,)
    assert volume.strangers == (stranger,)


def test_a_label_brings_no_disk_into_a_volume_with_a_temporary_uuid(fake_runner, mounted_volume):
    label = f"x\n\tTotal devices 1\n{ORIGINAL_LINES}"
    report = _report(1, CHOSEN_LINE).replace("none  uuid: fs-uuid", f"'{label}'  uuid: temporary")
    fake_runner.outputs["filesystem show"] = report
    fake_runner.outputs["blkid -p -s TYPE"] = "btrfs"
    with pytest.raises(LimError, match="does not say which disks"):
        filesystem.inspect(OPEN_ONE)
    mounted_volume(OPEN_ONE, total=1)
    assert filesystem.inspect(OPEN_ONE).paths == (OPEN_ONE,)


def test_umount_takes_every_disk_the_kernel_mounted_together(fake_runner, answers, mounted_volume):
    fake_runner.success_by_fragment["isLuks /dev/sdb"] = True
    fake_runner.success_by_fragment["status"] = True
    fake_runner.outputs["NAME,TYPE /dev/sdb"] = f"/dev/sdb disk\n{FIRST} crypt"
    fake_runner.outputs["findmnt -vlJo"] = MOUNTED_BTRFS.replace(OPEN_ONE, SECOND)
    mounted_volume(SECOND, FIRST, total=2)
    answers("sdb")
    single_drive.umount()
    assert [cmd[-1] for cmd in fake_runner.find("umount")] == [
        "/media/my data/.snapshots",
        "/media/my data",
    ]
    closed = [cmd[-1] for cmd in fake_runner.find("luksClose")]
    assert closed == [f"encrypteddrive-{uuid}" for uuid in (SECOND_UUID, FIRST_UUID)]


def test_a_raid1_mounted_with_one_disk_is_not_complete(mounted_volume, fake_runner):
    fake_runner.outputs["filesystem show"] = RAID1_REPORT
    mounted_volume(FIRST, total=2)
    assert not filesystem.inspect(FIRST).complete
    assert filesystem.inspect(SECOND).strangers == (FIRST,)
