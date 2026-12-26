import re
from pathlib import Path

import pytest

from lim.core import luks
from lim.core.errors import LimError
from lim.storage import raid1, single_drive, tables
from tests.unit.storage.conftest import FIRST_UUID, SINGLE_UUID

pytestmark = pytest.mark.usefixtures("block_devices")

NEEDS_A_KEY, WHOSE = "a key file of its own", "If this line belongs to that disk, write UUID="
REFUSED = {
    "older lim": ("old UUID={uuid} {key} luks\nold UUID=other /key luks\n", "name to two disks"),
    "shared key": ("mine UUID={uuid} {key} luks\nother UUID=other {key} luks\n", NEEDS_A_KEY),
    "twice": ("mine UUID={uuid} {key} luks\nother UUID={uuid} /key luks\n", "Keep one of these"),
    "twice, spelled": ("a PARTUUID=part-1 {key} luks\nb UUID={uuid} /key luks\n", "Keep one of"),
    "no key": ("mine UUID={uuid} none luks\n", NEEDS_A_KEY),
    "key on a stick": ("mine UUID={uuid} {key.parent}-x:LABEL=stick luks\n", NEEDS_A_KEY),
    "two fields": ("mine UUID={uuid}\n", NEEDS_A_KEY),
    "quoted": ('mine UUID="{uuid}" {key} luks\n', WHOSE),
    "partition": ("mine PARTUUID='part-1' {key} luks\n", WHOSE),
    "kernel name": ("mine /dev/sdb1 none luks\n", WHOSE),
    "part of a key": ("mine UUID={uuid} {key} luks,keyfile-offset=4096\n", "handle keyfile-offset"),
    "chip and older lim": (
        "mine UUID={uuid} none luks,tpm2-device=auto\nold UUID={uuid} {key} luks\n",
        "Keep one of these",
    ),
    "chip": ("mine UUID={uuid} none luks,tpm2-device=auto\n", tables.SURVIVES_FSTAB),
    "erased key": ("mine UUID={uuid} /run/key luks,keyfile-erase\n", "handle keyfile-erase"),
    "swap by UUID": ("swap UUID={uuid} /dev/urandom swap\n", "With swap, the start can destroy"),
}
ADVISED = {
    "no key": ("data UUID={uuid} none luks\n", "data UUID={uuid} {own} luks\n"),
    "shared key": (
        "data UUID={uuid} {key} luks\nother UUID=other {key} luks\n",
        "data UUID={uuid} {own} luks\nother UUID=other {key} luks\n",
    ),
    "partition": ("data PARTUUID=part-1 {key} luks\n", "data UUID={uuid} {key} luks\n"),
    "twice": (
        "data UUID={uuid} {key} luks\nother UUID={uuid} {own} luks\n",
        "data UUID={uuid} {key} luks\n",
    ),
}


@pytest.fixture
def written(monkeypatch, tmp_path, one_disk):
    monkeypatch.setattr(tables, "DISK_LINKS", tmp_path)
    for link in (f"by-uuid/{SINGLE_UUID}", "by-partuuid/part-1"):
        (tmp_path / link).parent.mkdir()
        (tmp_path / link).symlink_to("/dev/sdb1")

    def write(lines: str) -> str:
        key = luks.LUKS_KEY_DIRECTORY / "old.keyfile"
        own = luks.LUKS_KEY_DIRECTORY / f"encrypteddrive-{SINGLE_UUID}.keyfile"
        text = lines.format(uuid=SINGLE_UUID, key=key, own=own)
        luks.CRYPTTAB_PATH.write_text(text)
        return text

    return write


def test_a_link_left_over_from_the_disk_before_does_not_count(answers, written, tmp_path):
    (tmp_path / "by-uuid/gone").symlink_to("/dev/sdb1")
    written("gone UUID=gone /key luks\n")
    answers("sdb")
    single_drive.mount_on_boot()
    names = [row[0] for row in tables.rows(luks.CRYPTTAB_PATH.read_text())]
    assert names == ["gone", f"encrypteddrive-{SINGLE_UUID}"]


def _refusal(answers) -> str:
    answers("sdb")
    with pytest.raises(LimError) as refused:
        single_drive.mount_on_boot()
    return str(refused.value)


@pytest.mark.parametrize(("lines", "reason"), REFUSED.values(), ids=REFUSED.keys())
def test_a_line_lim_cannot_keep_is_named_and_left_alone(
    fake_runner, answers, written, lines, reason
):
    text = written(lines)
    said = _refusal(answers)
    assert reason in said
    assert text.splitlines()[0] in said
    assert luks.CRYPTTAB_PATH.read_text() == text
    assert fake_runner.find("luksAddKey") == []


@pytest.mark.parametrize(("before", "after"), ADVISED.values(), ids=ADVISED.keys())
def test_the_advice_ends_and_keeps_the_name_the_folder_and_the_start(
    answers, written, before, after
):
    luks.FSTAB_PATH.write_text("/dev/mapper/data /srv ext4 defaults 0 2\n")
    refused = written(before)
    said = _refusal(answers)
    assert all(field in said for field in set(written(after).split()) - set(refused.split()))
    answers("sdb")
    single_drive.mount_on_boot()
    assert tables.rows(luks.CRYPTTAB_PATH.read_text())[0][0] == "data"
    fstab = tables.rows(luks.FSTAB_PATH.read_text())
    assert [row[:2] for row in fstab] == [["/dev/mapper/data", "/srv"]]
    assert not any(tables.stops_the_boot(row) for row in fstab)


@pytest.mark.parametrize("beside", ["", "mine UUID={uuid} {own} luks\n"])
def test_a_line_that_formats_a_disk_is_never_led_to_the_chosen_one(answers, written, beside):
    written(beside + "swap /dev/sdb1 /dev/urandom swap,cipher=aes-xts-plain64\n")
    said = _refusal(answers)
    assert "UUID or PARTUUID of that disk" in said
    assert SINGLE_UUID not in said


def test_a_disk_keeps_its_own_key_file_when_another_line_uses_it_too(answers, written):
    text = written("data UUID={uuid} {own} luks\nother UUID=other {own} luks\n")
    answers("sdb")
    single_drive.mount_on_boot()
    first, second = text.splitlines()
    assert luks.CRYPTTAB_PATH.read_text().splitlines() == [f"{first},nofail", second]


def test_a_wrong_key_file_is_named_with_the_other_line_that_needs_it(fake_runner, answers, written):
    text = written("data UUID={uuid} {own} luks\nother UUID=other {own} luks\n")
    Path(text.split()[2]).write_text("the key of the other disk")
    fake_runner.returncodes["--test-passphrase"] = luks.WRONG_KEY
    said = _refusal(answers)
    assert ".old as the third field" in said
    assert text.splitlines()[1] in said


@pytest.mark.usefixtures("one_disk")
def test_a_volume_group_inside_the_disk_is_not_registered(fake_runner, answers):
    fake_runner.outputs["blkid -p -s USAGE"] = "raid"
    assert "found no file system" in _refusal(answers)
    assert not luks.CRYPTTAB_PATH.exists()


@pytest.mark.usefixtures("one_disk")
@pytest.mark.parametrize("tag", ["UUID", "TYPE"])
def test_a_disk_that_cannot_be_read_any_more_is_not_registered(fake_runner, answers, tag):
    fake_runner.outputs[f"blkid -p -s {tag}"] = ""
    assert "found no file system" in _refusal(answers)
    assert not luks.CRYPTTAB_PATH.exists()


@pytest.mark.usefixtures("one_disk")
@pytest.mark.parametrize(
    ("backing", "uuid", "refusal"),
    [
        ("/dev/sdq1", SINGLE_UUID, "/dev/sdb is a copy of /dev/sdq1"),
        ("/dev/sdq1", FIRST_UUID, "is still open for /dev/sdq1. Unmount it"),
        ("(null)", FIRST_UUID, "is still open for a disk that is no longer plugged in"),
    ],
)
def test_a_name_in_use_is_told_from_a_copy(fake_runner, answers, backing, uuid, refusal):
    name = f"encrypteddrive-{SINGLE_UUID}"
    fake_runner.success_by_fragment[f"status {name}"] = True
    fake_runner.success_by_fragment["isLuks /dev/sdq1"] = True
    fake_runner.outputs[f"status {name}"] = (
        f"{name} is active.\n  type:  LUKS2\n  device:  {backing}"
    )
    fake_runner.outputs["luksDump /dev/sdq1"] = f"UUID: {uuid}"
    answers("sdb")
    with pytest.raises(LimError, match=re.escape(refusal)) as refused:
        single_drive.mount()
    assert (f"cryptsetup close {name}" in str(refused.value)) == (uuid != SINGLE_UUID)


@pytest.mark.usefixtures("one_disk")
def test_a_copy_of_a_disk_the_desktop_has_open_is_refused(fake_runner, answers, mapped):
    mapped("another", FIRST_UUID)
    mapped("luks-desktop", SINGLE_UUID)
    fake_runner.success_by_fragment["isLuks /dev/sdq1"] = True
    fake_runner.outputs["status luks-desktop"] = "  type:  LUKS2\n  device:  /dev/sdq1"
    fake_runner.outputs["luksDump /dev/sdq1"] = f"UUID: {SINGLE_UUID}"
    answers("sdb")
    refusal = "/dev/sdb is a copy of /dev/sdq1, which is open as /dev/mapper/luks-desktop"
    with pytest.raises(LimError, match=refusal):
        single_drive.mount()
    assert fake_runner.find("luksOpen") == []


@pytest.mark.parametrize("same", ["sdb", "/dev/sdb", "sdb1"])
def test_raid1_asks_again_for_a_second_disk_that_is_the_first(fake_runner, answers, same):
    fake_runner.outputs["-nrpso NAME,TYPE /dev/sdb"] = "/dev/sdb1 part\n/dev/sdb disk"
    answers("sdb", same, same, "sdc")
    chosen = raid1._select_devices()
    assert [disk.path for disk in chosen] == ["/dev/sdb", "/dev/sdc"]
    assert fake_runner.find("luksFormat") == []


@pytest.mark.usefixtures("one_disk")
def test_raid1_boot_asks_again_for_the_volume_of_the_first_disk(fake_runner, answers):
    fake_runner.success_by_fragment["isLuks /dev/sdc1"] = True
    fake_runner.outputs["luksDump /dev/sdc1"] = f"UUID: {FIRST_UUID}"
    answers("sdb", "sdb1", "sdc")
    chosen = raid1._select_targets()
    assert [target.luks_path for target in chosen] == ["/dev/sdb1", "/dev/sdc1"]
    assert fake_runner.find("luksAddKey") == []


SET_UP = {
    "single": (single_drive.setup, ["sdb"]),
    "raid1-first": (raid1.setup, ["sdb"]),
    "raid1-second": (raid1.setup, ["sdc", "sdb"]),
    "raid1-asked-again": (raid1.setup, ["sdc", "sdc", "sdb"]),
}


@pytest.mark.parametrize(("command", "typed"), SET_UP.values(), ids=SET_UP.keys())
def test_an_encrypted_disk_is_not_set_up_again(fake_runner, answers, command, typed):
    fake_runner.outputs["lsblk -nrpo NAME /dev/sdb"] = "/dev/sdb\n/dev/sdb1"
    fake_runner.success_by_fragment["isLuks /dev/sdb1"] = True
    answers(*typed)
    with pytest.raises(LimError, match='run "wipefs --all /dev/sdb1" first'):
        command()
    assert {cmd[0] for kind, cmd, _ in fake_runner.calls if kind == "run"} <= {"lsblk"}


@pytest.mark.parametrize(("command", "typed"), SET_UP.values(), ids=SET_UP.keys())
def test_the_disk_of_the_running_system_is_not_set_up(fake_runner, answers, command, typed):
    fake_runner.outputs["findmnt -nvo SOURCE /"] = "/dev/sdb2"
    fake_runner.outputs["-nrpso NAME,TYPE /dev/sdb"] = "/dev/sdb2 part\n/dev/sdb disk"
    fake_runner.outputs["-nrpso NAME,TYPE /dev/sdc"] = "/dev/sdc disk"
    answers(*typed)
    with pytest.raises(LimError, match="/dev/sdb is the disk holding the running system"):
        command()
    assert [
        cmd for kind, cmd, _ in fake_runner.calls if kind != "output" and "sdb" in str(cmd)
    ] == []
