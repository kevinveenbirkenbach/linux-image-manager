import pytest

from lim.core import luks
from tests.e2e._dialog import Step
from tests.e2e.storage import _blockdev
from tests.e2e.storage._blockdev import (
    ADD_KEY,
    OPEN,
    confirm,
    opens,
    passphrase_after,
    select,
)

pytestmark = _blockdev.BOOT_STORAGE
NEW_PHRASE = "lim-e2e-new-phrase"


def test_the_key_file_adds_a_new_passphrase_when_the_old_one_is_lost(lim, single):
    drive = single("drive")
    path = drive.partition_path
    lim("single-boot", [select(drive), passphrase_after(ADD_KEY)])
    key = luks.LUKS_KEY_DIRECTORY / f"{_blockdev.lasting_name(path)}.keyfile"
    assert not opens(path, NEW_PHRASE)

    _blockdev.run(
        ["cryptsetup", "luksAddKey", *_blockdev.LUKS_FLAGS, "--key-file", str(key), path],
        stdin_text=f"{NEW_PHRASE}\n",
    )

    assert opens(path, NEW_PHRASE)


def test_a_stolen_passphrase_stops_opening_the_disk_once_a_new_one_is_in(single):
    path = single("drive").partition_path
    old = _blockdev.THROWAWAY_LUKS_PHRASE

    _blockdev.run(
        ["cryptsetup", "luksAddKey", *_blockdev.LUKS_FLAGS, path],
        stdin_text=f"{old}\n{NEW_PHRASE}\n",
    )
    assert opens(path, NEW_PHRASE)
    _blockdev.run(["cryptsetup", "luksRemoveKey", "--batch-mode", path], stdin_text=f"{old}\n")

    assert opens(path, NEW_PHRASE)
    assert not opens(path, old)


def test_nothing_opens_a_disk_when_every_key_is_lost_and_it_can_only_be_set_up_again(lim, single):
    lost, other = single("lost"), single("other")
    path = lost.partition_path
    lim("single-boot", [select(other), passphrase_after(ADD_KEY)])
    key = luks.LUKS_KEY_DIRECTORY / f"{_blockdev.lasting_name(other.partition_path)}.keyfile"

    assert _blockdev.unlocks_with_keyfile(other.partition_path, key)
    assert not _blockdev.unlocks_with_keyfile(path, key)
    assert not opens(path, NEW_PHRASE)
    guesses = [Step(OPEN, NEW_PHRASE), *[Step("No key available", NEW_PHRASE)] * 2]
    with pytest.raises(AssertionError, match="luksOpen"):
        lim("mount", [select(lost), *guesses])
    assert _blockdev.mappings(lost) == []

    _blockdev.run(["wipefs", "--all", path], stdin_text=None)
    questions = ("New passphrase of the disk", "Repeat the passphrase of the disk")
    new_phrase = [Step(question, NEW_PHRASE) for question in questions]
    lim("single", [select(lost), confirm(lost), Step("overwritten with zeros", ""), *new_phrase])
    folder = _blockdev.MEDIA / _blockdev.lasting_name(lost.partition_path)
    assert folder.is_mount()
    assert not (folder / _blockdev.PAYLOAD_NAME).exists()
    assert opens(lost.partition_path, NEW_PHRASE)
    assert not opens(lost.partition_path, _blockdev.THROWAWAY_LUKS_PHRASE)


def test_only_a_wrong_key_counts_as_one_that_does_not_open_the_disk(tmp_path):
    disk, empty = (_blockdev.sparse(tmp_path / name, 32) for name in ("disk", "empty"))
    _blockdev.luks_format(str(disk))
    key = tmp_path / "key"
    key.write_text(NEW_PHRASE)
    assert opens(str(disk), _blockdev.THROWAWAY_LUKS_PHRASE)
    assert not opens(str(disk), NEW_PHRASE)
    assert not _blockdev.unlocks_with_keyfile(str(disk), key)
    for no_disk in (empty, tmp_path / "gone"):
        with pytest.raises(AssertionError, match="says nothing of the key"):
            opens(str(no_disk), NEW_PHRASE)
        with pytest.raises(AssertionError, match="says nothing of the key"):
            _blockdev.unlocks_with_keyfile(str(no_disk), key)
