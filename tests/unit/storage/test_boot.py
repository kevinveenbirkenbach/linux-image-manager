import os
import signal

import pytest

from lim.core import luks
from lim.core.errors import LimError
from lim.storage import raid1, single_drive, tables
from tests.unit.storage.conftest import FIRST_UUID, SECOND_UUID, SINGLE_UUID, btrfs_says
from tests.unit.storage.test_setup import RAID1_REPORT

SINGLE = f"encrypteddrive-{SINGLE_UUID}"


@pytest.fixture
def two_disks(fake_runner, block_devices):
    fake_runner.success_by_fragment["isLuks /dev/sdb"] = True
    fake_runner.success_by_fragment["isLuks /dev/sdc"] = True
    btrfs_says(fake_runner, RAID1_REPORT)
    luks.LUKS_KEY_DIRECTORY.mkdir()


@pytest.mark.usefixtures("one_disk")
def test_a_registered_disk_cannot_stop_the_boot(answers, media):
    answers("sdb")
    single_drive.mount_on_boot()
    key = luks.LUKS_KEY_DIRECTORY / f"{SINGLE}.keyfile"
    assert luks.CRYPTTAB_PATH.read_text() == f"{SINGLE} UUID={SINGLE_UUID} {key} luks,nofail\n"
    assert tables.rows(luks.FSTAB_PATH.read_text()) == [
        [
            f"/dev/mapper/{SINGLE}",
            str(media / SINGLE),
            "ext4",
            f"defaults,{tables.SURVIVES_FSTAB}",
            "0",
            "2",
        ]
    ]


@pytest.mark.usefixtures("one_disk")
def test_a_second_run_adds_no_key_and_no_line(fake_runner, answers):
    answers("sdb", "sdb")
    single_drive.mount_on_boot()
    before = luks.CRYPTTAB_PATH.read_text(), luks.FSTAB_PATH.read_text()
    single_drive.mount_on_boot()
    assert (luks.CRYPTTAB_PATH.read_text(), luks.FSTAB_PATH.read_text()) == before
    assert len(fake_runner.find("luksAddKey")) == 1


@pytest.mark.usefixtures("one_disk")
def test_an_open_disk_is_not_closed(fake_runner, answers):
    fake_runner.outputs["NAME,TYPE /dev/sdb1"] = f"/dev/sdb1 part\n/dev/mapper/{SINGLE} crypt"
    fake_runner.success_by_fragment[f"status {SINGLE}"] = True
    answers("sdb")
    single_drive.mount_on_boot()
    assert fake_runner.find("luksClose") == fake_runner.find("luksOpen") == []


@pytest.mark.usefixtures("one_disk")
def test_a_key_file_that_does_not_open_the_disk_is_never_overwritten(fake_runner, answers):
    key = luks.LUKS_KEY_DIRECTORY / "my;disk.keyfile"
    key.write_text("the key of another day")
    line = f"data UUID={SINGLE_UUID} {key} luks\n"
    luks.CRYPTTAB_PATH.write_text(line)
    fake_runner.returncodes["--test-passphrase"] = luks.WRONG_KEY
    answers("sdb")
    with pytest.raises(LimError, match=f"mv --backup=numbered '{key}' '{key}.old'"):
        single_drive.mount_on_boot()
    assert key.read_text() == "the key of another day"
    assert luks.CRYPTTAB_PATH.read_text() == line


@pytest.mark.usefixtures("one_disk")
def test_a_line_that_names_the_file_system_is_kept_and_not_doubled(answers):
    luks.FSTAB_PATH.write_text("UUID=fs-uuid /srv/data btrfs defaults 0 2\n")
    answers("sdb")
    single_drive.mount_on_boot()
    rows = tables.rows(luks.FSTAB_PATH.read_text())
    options = f"defaults,{tables.SURVIVES_FSTAB}"
    assert rows == [["UUID=fs-uuid", "/srv/data", "btrfs", options, "0", "2"]]


@pytest.mark.usefixtures("one_disk")
def test_lines_of_other_disks_that_still_stop_the_start_are_named(answers, capsys):
    luks.CRYPTTAB_PATH.write_text("encrypteddrive-sdx UUID=gone /key luks\nroot UUID=r none\n")
    luks.FSTAB_PATH.write_text("/dev/mapper/encrypteddrive-sdx /media/x btrfs defaults 0 2\n")
    answers("sdb")
    single_drive.mount_on_boot()
    said = [
        line for line in capsys.readouterr().out.splitlines() if "still stops the start" in line
    ]
    assert [line.rpartition("is gone: ")[2] for line in said] == [
        "encrypteddrive-sdx UUID=gone /key luks",
        "/dev/mapper/encrypteddrive-sdx /media/x btrfs defaults 0 2",
    ]


@pytest.mark.usefixtures("one_disk")
def test_a_failure_after_the_key_was_added_takes_everything_back(answers, monkeypatch, capsys):
    luks.FSTAB_PATH.write_text("# mine\n")
    real = tables.change

    def stop_at_fstab(path, edit, undo):
        real(path, edit, undo)
        if path == luks.FSTAB_PATH:
            raise KeyboardInterrupt

    monkeypatch.setattr(tables, "change", stop_at_fstab)
    answers("sdb")
    with pytest.raises(KeyboardInterrupt):
        single_drive.mount_on_boot()
    assert luks.FSTAB_PATH.read_text() == "# mine\n"
    assert not luks.CRYPTTAB_PATH.exists()
    assert list(luks.LUKS_KEY_DIRECTORY.iterdir()) == []
    assert "Everything this run changed is undone." in capsys.readouterr().out


@pytest.mark.usefixtures("one_disk")
def test_a_key_that_a_line_still_names_is_kept(answers, monkeypatch, capsys, fake_runner):
    real = tables.change

    def edited_meanwhile(path, edit, undo):
        if path == luks.FSTAB_PATH:
            luks.CRYPTTAB_PATH.write_text(f"{luks.CRYPTTAB_PATH.read_text()}# by hand\n")
            raise KeyboardInterrupt
        real(path, edit, undo)

    monkeypatch.setattr(tables, "change", edited_meanwhile)
    answers("sdb")
    with pytest.raises(KeyboardInterrupt):
        single_drive.mount_on_boot()
    key = luks.LUKS_KEY_DIRECTORY / f"{SINGLE}.keyfile"
    assert key.exists()
    assert fake_runner.find("luksRemoveKey") == []
    said = capsys.readouterr().out
    assert f"{luks.CRYPTTAB_PATH} still names it" in said
    assert f"cryptsetup luksRemoveKey UUID={SINGLE_UUID} {key} && rm {key}" in said


@pytest.mark.usefixtures("one_disk")
def test_a_new_key_goes_again_when_its_line_was_there_before(answers, fake_runner):
    key = luks.LUKS_KEY_DIRECTORY / "data.keyfile"
    line = f"data UUID={SINGLE_UUID} {key} luks\n"
    luks.CRYPTTAB_PATH.write_text(line)
    fake_runner.outputs["blkid -p -s USAGE"] = "raid"
    answers("sdb")
    with pytest.raises(LimError, match="holds no file system"):
        single_drive.mount_on_boot()
    assert not key.exists()
    assert luks.CRYPTTAB_PATH.read_text() == line


@pytest.mark.usefixtures("one_disk")
def test_a_stop_while_a_table_is_written_leaves_no_copy_of_it(answers, monkeypatch):
    mkstemp = tables.tempfile.mkstemp

    def stopped(**options):
        made = mkstemp(**options)
        os.kill(os.getpid(), signal.SIGINT)
        return made

    monkeypatch.setattr(tables.tempfile, "mkstemp", stopped)
    answers("sdb")
    with pytest.raises(KeyboardInterrupt):
        single_drive.mount_on_boot()
    assert [path.name for path in luks.CRYPTTAB_PATH.parent.iterdir()] == ["luks-keys"]


@pytest.mark.usefixtures("two_disks")
def test_the_raid1_line_names_the_file_system_and_not_a_disk(answers, media):
    answers("sdb", "sdc")
    raid1.mount_on_boot()
    names = [row[0] for row in tables.rows(luks.CRYPTTAB_PATH.read_text())]
    assert names == [
        f"encrypteddrive-{FIRST_UUID}",
        f"encrypteddrive-{SECOND_UUID}",
    ]
    row = tables.rows(luks.FSTAB_PATH.read_text())[0]
    assert row[:2] == ["UUID=fs-uuid", str(media / "encrypteddrive-fs-uuid")]


@pytest.mark.usefixtures("two_disks")
def test_every_older_raid1_line_keeps_its_folder_and_gets_the_options(answers):
    names = [f"/dev/mapper/encrypteddrive-{uuid}" for uuid in (FIRST_UUID, SECOND_UUID)]
    folders = ["/media/encrypteddrive-sda", "/media/encrypteddrive-sdb"]
    luks.FSTAB_PATH.write_text(
        "".join(
            f"{name} {folder} btrfs   defaults   0  2\n"
            for name, folder in zip(names, folders, strict=True)
        )
    )
    answers("sdb", "sdc")
    raid1.mount_on_boot()
    rows = tables.rows(luks.FSTAB_PATH.read_text())
    options = f"defaults,{tables.SURVIVES_FSTAB}"
    assert [row[:4] for row in rows] == [
        ["UUID=fs-uuid", folder, "btrfs", options] for folder in folders
    ]


@pytest.mark.usefixtures("two_disks")
def test_one_half_of_a_raid1_is_not_registered_alone(answers):
    answers("sdb")
    with pytest.raises(LimError, match=r"has 2 disk\(s\)"):
        single_drive.mount_on_boot()
    assert not luks.CRYPTTAB_PATH.exists()


@pytest.mark.usefixtures("two_disks")
def test_a_raid1_that_runs_without_its_second_disk_is_not_registered(answers, mounted_volume):
    mounted_volume(f"/dev/mapper/encrypteddrive-{FIRST_UUID}", total=2)
    answers("sdb", "sdc")
    with pytest.raises(LimError, match="a RAID1 runs without this disk"):
        raid1.mount_on_boot()
    assert not luks.CRYPTTAB_PATH.exists()


@pytest.mark.usefixtures("one_disk")
def test_a_command_that_dies_leaves_no_key_file(answers, fake_runner):
    fake_runner.failures.add("luksAddKey")
    fake_runner.returncodes["luksRemoveKey"] = luks.WRONG_KEY
    answers("sdb")
    with pytest.raises(LimError, match="/dev/sdb1"):
        single_drive.mount_on_boot()
    assert list(luks.LUKS_KEY_DIRECTORY.iterdir()) == []


MAPPED = f"/dev/mapper/{SINGLE} /data ext4 {{}} 0 2\n"
SHUT, BY_UUID = "luks,noauto", "UUID=fs-uuid /data ext4 {} 0 2\n"
MOUNTS_BY_ITSELF = {
    ("luks", BY_UUID.format("defaults")): True,
    ("luks", BY_UUID.format("noauto")): False,
    ("luks", BY_UUID.format("noauto,x-systemd.automount")): True,
    ("luks", MAPPED.format("noauto") + BY_UUID.format("defaults")): True,
    (SHUT, ""): True,
    (SHUT, BY_UUID.format("defaults")): False,
}


@pytest.mark.usefixtures("one_disk")
@pytest.mark.parametrize(("tables", "mounts"), MOUNTS_BY_ITSELF.items())
def test_lim_says_what_systemd_does_with_noauto(fake_runner, answers, capsys, tables, mounts):
    fake_runner.success_by_fragment["--test-passphrase"] = True
    (key := luks.LUKS_KEY_DIRECTORY / f"{SINGLE}.keyfile").touch()
    luks.CRYPTTAB_PATH.write_text(f"{SINGLE} UUID={SINGLE_UUID} {key} {tables[0]}\n")
    luks.FSTAB_PATH.write_text(tables[1])
    answers("sdb")
    single_drive.mount_on_boot()
    assert ("not mount" in capsys.readouterr().out.splitlines()[-1]) is not mounts
