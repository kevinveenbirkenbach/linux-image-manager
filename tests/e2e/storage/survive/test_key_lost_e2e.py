import subprocess

from lim.core import luks
from tests.e2e.storage import _blockdev
from tests.e2e.storage._blockdev import ADD_KEY, passphrase_after, select

pytestmark = _blockdev.BOOT_STORAGE
NEW_PHRASE = "lim-e2e-new-phrase"


def _opens(device_path: str, phrase: str) -> bool:
    done = subprocess.run(
        ["cryptsetup", "open", "--test-passphrase", device_path],
        input=f"{phrase}\n",
        text=True,
        check=False,
        timeout=_blockdev.TOOL_TIMEOUT_SECONDS,
    )
    return done.returncode == 0


def test_the_key_file_adds_a_new_passphrase_when_the_old_one_is_lost(lim, single):
    drive = single("drive")
    path = drive.partition_path
    lim("single-boot", [select(drive), passphrase_after(ADD_KEY)])
    key = luks.LUKS_KEY_DIRECTORY / f"{_blockdev.lasting_name(path)}.keyfile"
    assert not _opens(path, NEW_PHRASE)

    _blockdev.run(
        ["cryptsetup", "luksAddKey", *_blockdev.LUKS_FLAGS, "--key-file", str(key), path],
        stdin_text=f"{NEW_PHRASE}\n",
    )

    assert _opens(path, NEW_PHRASE)


def test_a_stolen_passphrase_stops_opening_the_disk_once_a_new_one_is_in(single):
    path = single("drive").partition_path
    old = _blockdev.THROWAWAY_LUKS_PHRASE

    _blockdev.run(
        ["cryptsetup", "luksAddKey", *_blockdev.LUKS_FLAGS, path],
        stdin_text=f"{old}\n{NEW_PHRASE}\n",
    )
    assert _opens(path, NEW_PHRASE)
    _blockdev.run(["cryptsetup", "luksRemoveKey", "--batch-mode", path], stdin_text=f"{old}\n")

    assert _opens(path, NEW_PHRASE)
    assert not _opens(path, old)
