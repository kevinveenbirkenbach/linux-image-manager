import stat
from pathlib import Path

import pytest

from lim.core import luks
from lim.core.errors import LimError

UUID = "12345678-abcd-4bcd-8bcd-123456789abc"
LUKS_DUMP = f"""\
LUKS header information
Version:        2
UUID:           {UUID}
"""


def test_luks_uuid_parsed_from_dump(fake_runner):
    fake_runner.outputs["luksDump"] = LUKS_DUMP
    assert luks.luks_uuid("/dev/sda1") == UUID


@pytest.mark.parametrize(
    "written", ["", "/../../../x", "$(id);x", "12345678-abcd-4bcd-8bcd-123456789abc/x"]
)
def test_a_uuid_that_is_no_uuid_never_becomes_a_name(fake_runner, written):
    fake_runner.outputs["luksDump"] = f"Version: 1\nUUID:          \t{written}\n"
    with pytest.raises(LimError, match="no valid UUID"):
        luks.luks_uuid("/dev/sda1")


@pytest.mark.parametrize("written", [f"$(id)\nLabel: x\nUUID: {UUID}", f"\n{UUID}"])
def test_no_other_line_stands_in_for_a_broken_uuid(fake_runner, written):
    fake_runner.outputs["luksDump"] = f"Version: 2\nUUID:          \t{written}\n"
    with pytest.raises(LimError, match="no valid UUID"):
        luks.luks_uuid("/dev/sda1")


@pytest.fixture
def key(tmp_path, fake_runner):
    fake_runner.outputs["luksDump /dev/sda1"] = LUKS_DUMP
    folder = tmp_path / "luks-keys"
    folder.mkdir()
    return folder / "encrypteddrive-1234.keyfile"


def test_a_key_file_is_random_root_only_and_on_disk_before_the_drive_knows_it(fake_runner, key):
    secret = luks.new_secret()
    luks.add_key("/dev/sda1", key, secret)

    commands = fake_runner.commands()
    (add_key,) = fake_runner.find("cryptsetup luksAddKey /dev/sda1 /proc/")
    assert commands.index(["sync"]) < commands.index(add_key)
    assert (add_key, True) in fake_runner.sudo_log
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    assert key.read_text() == secret != luks.new_secret()
    assert len(key.read_bytes()) == luks.KEY_BYTES


def test_a_key_folder_is_made_for_root_only_and_an_existing_one_stays_as_it_is(key):
    key.parent.chmod(0o750)
    luks.add_key("/dev/sda1", key, "secret")
    assert stat.S_IMODE(key.parent.stat().st_mode) == 0o750
    fresh = key.parent / "new/drive.keyfile"
    luks.add_key("/dev/sda1", fresh, "secret")
    assert stat.S_IMODE(fresh.parent.stat().st_mode) == 0o700


def test_the_drive_gets_the_new_key_although_an_old_file_is_put_back(fake_runner, key, monkeypatch):
    added = []

    def put_back(cmd, **options):
        if "luksAddKey" in cmd:
            key.write_text("old")
            added.append(Path(cmd[-1]).read_text())
        return fake_runner.run(cmd, **options)

    monkeypatch.setattr(luks.runner, "run", put_back)
    with pytest.raises(LimError, match="Another program replaced the new key file"):
        luks.add_key("/dev/sda1", key, "new")
    assert added == ["new"]


def test_a_key_file_that_exists_is_not_written(fake_runner, key):
    key.write_text("the key of another drive")
    with pytest.raises(FileExistsError):
        luks.add_key("/dev/sda1", key, "new")
    assert key.read_text() == "the key of another drive"
    assert fake_runner.find("luksAddKey") == []


def test_a_key_that_does_not_open_the_drive_fails(fake_runner, key):
    fake_runner.returncodes["--test-passphrase"] = luks.WRONG_KEY
    with pytest.raises(LimError, match="does not open /dev/sda1"):
        luks.add_key("/dev/sda1", key, "new")


@pytest.mark.parametrize("written", ["new", "ne", ""])
def test_a_dropped_key_loses_its_slot_and_its_file(fake_runner, key, written):
    key.write_text(written)
    luks.drop_key("/dev/sda1", UUID, key, "new")
    remove = ["cryptsetup", "luksRemoveKey", "--key-file=-", "/dev/sda1"]
    assert ("run", remove, "new") in fake_runner.calls
    assert not key.exists()


def test_a_key_the_drive_does_not_know_loses_only_its_file(fake_runner, key):
    key.write_text("new")
    fake_runner.returncodes["luksRemoveKey"] = luks.WRONG_KEY
    luks.drop_key("/dev/sda1", UUID, key, "new")
    assert not key.exists()


def test_a_slot_goes_although_its_key_file_is_gone(fake_runner, key):
    luks.drop_key("/dev/sda1", UUID, key, "new")
    assert fake_runner.find("luksRemoveKey", "/dev/sda1")


def test_an_old_key_file_put_back_meanwhile_keeps_its_slot(fake_runner, key):
    key.write_bytes(b"\xff the old key")
    luks.drop_key("/dev/sda1", UUID, key, "new")
    assert [text for _, cmd, text in fake_runner.calls if "luksRemoveKey" in cmd] == ["new"]
    assert key.read_bytes() == b"\xff the old key"


def test_a_key_file_stays_when_its_slot_cannot_be_removed(fake_runner, key):
    key.write_text("new")
    fake_runner.returncodes["luksRemoveKey"] = 4
    with pytest.raises(LimError, match="could not remove the key slot"):
        luks.drop_key("/dev/sda1", UUID, key, "new")
    assert key.exists()


def test_a_key_file_stays_when_another_disk_took_the_name_of_the_drive(fake_runner, key):
    key.write_text("new")
    fake_runner.outputs["luksDump /dev/sda1"] = LUKS_DUMP.replace("1234", "4321")
    with pytest.raises(LimError, match="/dev/sda1 is another disk now"):
        luks.drop_key("/dev/sda1", UUID, key, "new")
    assert key.exists()
    assert fake_runner.find("luksRemoveKey") == []


@pytest.mark.parametrize("too_long", ["x" * 513, "ä" * 257])
def test_a_passphrase_cryptsetup_could_never_read_again_is_asked_again(answers, too_long):
    longest = "x" * 512
    answers(too_long, too_long, longest, longest)
    assert luks.ask_new_passphrase("for a test") == longest
