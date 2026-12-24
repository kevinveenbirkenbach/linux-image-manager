import stat

import pytest

from lim.core import luks
from lim.core.errors import LimError

LUKS_DUMP = """\
LUKS header information
Version:        2
UUID:           12345678-abcd-4bcd-8bcd-123456789abc
"""


def test_luks_uuid_parsed_from_dump(fake_runner):
    fake_runner.outputs["luksDump"] = LUKS_DUMP
    assert luks.luks_uuid("/dev/sda1") == "12345678-abcd-4bcd-8bcd-123456789abc"


@pytest.mark.parametrize(
    "written", ["", "/../../../x", "$(id);x", "12345678-abcd-4bcd-8bcd-123456789abc/x"]
)
def test_a_uuid_that_is_no_uuid_never_becomes_a_name(fake_runner, written):
    fake_runner.outputs["luksDump"] = f"Version: 1\nUUID:          \t{written}\n"
    with pytest.raises(LimError, match="no valid UUID"):
        luks.luks_uuid("/dev/sda1")


@pytest.fixture
def key(tmp_path):
    folder = tmp_path / "luks-keys"
    folder.mkdir()
    return folder / "encrypteddrive-1234.keyfile"


def test_a_key_file_is_random_root_only_and_on_disk_before_the_drive_knows_it(fake_runner, key):
    luks.add_key("/dev/sda1", key)

    commands = fake_runner.commands()
    create_dir = ["install", "-d", "-m", "0700", str(key.parent)]
    add_key = ["cryptsetup", "luksAddKey", "/dev/sda1", str(key)]
    assert commands.index(create_dir) < commands.index(["sync"]) < commands.index(add_key)
    assert (create_dir, True) in fake_runner.sudo_log
    assert (add_key, True) in fake_runner.sudo_log
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    assert len(key.read_bytes()) == luks.KEY_BYTES
    assert len(set(key.read_bytes())) > 200


def test_a_key_file_that_exists_is_not_written(fake_runner, key):
    key.write_text("the key of another drive")
    with pytest.raises(FileExistsError):
        luks.add_key("/dev/sda1", key)
    assert key.read_text() == "the key of another drive"
    assert fake_runner.find("luksAddKey") == []


def test_a_key_that_does_not_open_the_drive_fails(fake_runner, key):
    fake_runner.returncodes["--test-passphrase"] = luks.WRONG_KEY
    with pytest.raises(LimError, match="does not open /dev/sda1"):
        luks.add_key("/dev/sda1", key)


def test_a_dropped_key_leaves_the_drive_before_its_file_goes(fake_runner, key):
    key.touch()
    luks.drop_key("/dev/sda1", key)
    assert fake_runner.find("luksRemoveKey", "/dev/sda1", str(key))
    assert not key.exists()


def test_a_key_the_drive_does_not_know_loses_only_its_file(fake_runner, key):
    key.touch()
    fake_runner.returncodes["--test-passphrase"] = luks.WRONG_KEY
    luks.drop_key("/dev/sda1", key)
    assert fake_runner.find("luksRemoveKey") == []
    assert not key.exists()


def test_a_key_file_stays_when_the_drive_cannot_be_asked(fake_runner, key):
    key.touch()
    fake_runner.returncodes["--test-passphrase"] = 4
    with pytest.raises(LimError, match="could not test"):
        luks.drop_key("/dev/sda1", key)
    assert key.exists()
