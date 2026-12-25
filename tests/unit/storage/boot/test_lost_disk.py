import pytest

from lim.core import luks
from lim.core.errors import LimError
from lim.storage import common, raid1, single_drive, tables
from tests.unit.storage.conftest import FIRST_UUID, SECOND_UUID, btrfs_says
from tests.unit.storage.test_setup import RAID1_REPORT

pytestmark = pytest.mark.usefixtures("block_devices")

LOST = "encrypteddrive-sda UUID=lost KEYS/sda luks\n"
SINGLE = "encrypteddrive-sdx UUID=single KEYS/sdx luks\n"
LEFT = f"encrypteddrive-sdb UUID={FIRST_UUID} KEYS/sdb luks\n"
OLD_LINE = "/dev/mapper/encrypteddrive-sda /media/encrypteddrive-sda btrfs   ro   0       2\n"
OWN_FOLDER = f"btrfs defaults,{tables.SURVIVES_FSTAB} 0 2\n"
BY_HAND = "/dev/mapper/data /srv/data ext4 defaults 0 2\n"
TAKEN_OVER = f"UUID=fs-uuid /media/encrypteddrive-sda btrfs ro,{tables.SURVIVES_FSTAB} 0 2\n"


@pytest.fixture
def register(fake_runner, registry, monkeypatch, answers):
    keys = registry / "luks-keys"
    keys.mkdir()
    for name in (f"encrypteddrive-{SECOND_UUID}.keyfile", "sdb", "sdc"):
        (keys / name).touch()
    for disk in ("/dev/sdb", "/dev/sdc"):
        fake_runner.success_by_fragment[f"isLuks {disk}"] = True
    monkeypatch.setattr(luks, "opens_with", lambda _path, _key: True)

    def run(crypttab: str, fstab: str, *takes_over: str) -> str:
        report = RAID1_REPORT
        for row in tables.rows(crypttab):
            report = report.replace(common.own_name(row[1].removeprefix("UUID=")), row[0])
        btrfs_says(fake_runner, report)
        luks.CRYPTTAB_PATH.write_text(crypttab.replace("KEYS", str(keys)))
        luks.FSTAB_PATH.write_text(fstab)
        answers("sdb", "sdc", *takes_over)
        raid1.mount_on_boot()
        return luks.FSTAB_PATH.read_text()

    return run


def test_the_line_of_a_lost_disk_becomes_the_line_of_the_raid1(register, capsys):
    assert register(LOST + LEFT, BY_HAND + OLD_LINE, "y") == BY_HAND + TAKEN_OVER
    said = capsys.readouterr().out
    mounts = "mounts /dev/mapper/encrypteddrive-sda on /media/encrypteddrive-sda, but its disk, "
    assert f"{mounts}UUID=lost, is not plugged in" in said
    assert f"Changing the line : {' '.join(OLD_LINE.split())}" in said
    assert f"to                : {TAKEN_OVER.strip()}" in said
    assert "Adding the line   : UUID" not in said


def test_a_second_run_leaves_the_line_as_it_is(register):
    once = register(LOST + LEFT, OLD_LINE, "y")
    assert register(luks.CRYPTTAB_PATH.read_text(), once) == once


def test_the_line_stays_when_the_disk_is_not_the_lost_one(register, capsys, media):
    fstab = register(LOST + LEFT, OLD_LINE, "n")
    assert fstab == f"{OLD_LINE}UUID=fs-uuid {media}/encrypteddrive-fs-uuid {OWN_FOLDER}"
    assert "still stops the start" in capsys.readouterr().out


def test_a_line_with_the_label_of_the_raid1_is_refused_before_any_question(register, fake_runner):
    fake_runner.outputs["blkid -p -s LABEL"] = "raid"
    fstab = OLD_LINE + "LABEL=raid /srv/raid btrfs defaults 0 2\n"
    with pytest.raises(LimError, match="LABEL=raid /srv/raid"):
        register(LOST + LEFT, fstab)
    assert luks.FSTAB_PATH.read_text() == fstab


@pytest.mark.parametrize(
    "crypttab",
    [
        LEFT + LOST,
        LOST + LEFT + f"encrypteddrive-sdc UUID={SECOND_UUID} KEYS/sdc luks\n",
        LOST + SINGLE + LEFT,
        SINGLE.replace("sdx", "sda", 1) + LOST + LEFT,
        LOST + LEFT.replace("encrypteddrive-sdb", f"encrypteddrive-{FIRST_UUID}"),
    ],
    ids=[
        "after-it",
        "no-disk-was-lost",
        "not-next-to-it",
        "two-disks-of-one-name",
        "registered-by-a-newer-lim",
    ],
)
def test_the_line_of_another_disk_is_named_and_kept(register, capsys, crypttab, media):
    fstab = register(crypttab, OLD_LINE)
    assert fstab == f"{OLD_LINE}UUID=fs-uuid {media}/encrypteddrive-fs-uuid {OWN_FOLDER}"
    assert "still stops the start" in capsys.readouterr().out


def test_the_question_names_every_folder_it_is_about(register, capsys):
    by_hand = "/dev/mapper/encrypteddrive-sda /srv/hand auto noauto,subvol=x 0 0\n"
    fstab = register(LOST + LEFT, OLD_LINE + by_hand, "y")
    assert " on /media/encrypteddrive-sda and /srv/hand, but its disk" in capsys.readouterr().out
    assert [row[:2] for row in tables.rows(fstab)] == [
        ["UUID=fs-uuid", "/media/encrypteddrive-sda"],
        ["UUID=fs-uuid", "/srv/hand"],
    ]


@pytest.mark.parametrize(
    ("old", "by_hand"),
    [("encrypteddrive-sda", "data"), ("UUID=lost", "/dev/disk/by-id/lost")],
)
def test_a_crypttab_line_written_by_hand_is_no_lost_disk(register, old, by_hand):
    line = OLD_LINE.replace("/dev/mapper/encrypteddrive-sda", f"/dev/mapper/{by_hand}")
    line = line if old == "encrypteddrive-sda" else OLD_LINE
    assert line in register(LOST.replace(old, by_hand) + LEFT, line)


@pytest.mark.parametrize("beside", ["", OLD_LINE.replace("/media/", "/srv/")])
def test_the_line_of_another_file_system_is_kept(register, beside):
    line = beside + OLD_LINE.replace("btrfs", "ext4")
    assert line in register(LOST + LEFT, line)


@pytest.mark.parametrize("place", ["plugged-in", "plugged-in-and-quoted", "open"])
def test_the_line_of_a_disk_that_is_still_there_is_kept(
    register, disk_link, monkeypatch, tmp_path, place
):
    crypttab = LOST + LEFT
    if place.startswith("plugged-in"):
        disk_link("by-uuid/lost", str(tmp_path))
        crypttab = crypttab.replace("UUID=lost", 'UUID="lost"') if "quoted" in place else crypttab
    else:
        monkeypatch.setattr("lim.storage.crypttab.MAPPER_FOLDER", f"{tmp_path}/")
        (tmp_path / "encrypteddrive-sda").touch()
    assert OLD_LINE in register(crypttab, OLD_LINE)


def test_a_raid1_with_a_line_of_its_own_takes_over_no_other(register):
    own = f"UUID=fs-uuid /srv/raid btrfs ro,{tables.SURVIVES_FSTAB} 0 2\n"
    assert register(LOST + LEFT, OLD_LINE + own) == OLD_LINE + own


def test_a_raid1_without_any_line_gets_a_new_one(register, media):
    line = f"UUID=fs-uuid {media}/encrypteddrive-fs-uuid {OWN_FOLDER}"
    assert register(LOST + LEFT, BY_HAND) == BY_HAND + line


@pytest.mark.usefixtures("register")
def test_a_single_disk_takes_over_no_line(fake_runner, answers):
    fake_runner.outputs["blkid -p -s TYPE"] = "ext4"
    luks.CRYPTTAB_PATH.write_text((LOST + LEFT).replace("KEYS", str(luks.LUKS_KEY_DIRECTORY)))
    line = OLD_LINE.replace("btrfs", "ext4")
    luks.FSTAB_PATH.write_text(line)
    answers("sdb")
    single_drive.mount_on_boot()
    assert luks.FSTAB_PATH.read_text().startswith(line)


@pytest.mark.parametrize("source", ["UUID=lost", 'UUID="lost"'])
def test_a_disk_that_lim_names_by_its_uuid_is_no_lost_half_of_a_raid1(register, source):
    named = f"{common.NAME_PREFIX}lost"
    line = OLD_LINE.replace("encrypteddrive-sda", named)
    lost = LOST.replace("encrypteddrive-sda", named).replace("UUID=lost", source)
    assert line in register(lost + LEFT, line)
