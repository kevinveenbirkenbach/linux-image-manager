import os
import re
import secrets
from pathlib import Path

from lim.core import runner, ui
from lim.core.errors import LimError

LUKS_KEY_DIRECTORY = Path("/etc/luks-keys")
CRYPTTAB_PATH = Path("/etc/crypttab")
FSTAB_PATH = Path("/etc/fstab")
KEY_BYTES = 4096
WRONG_KEY = 2
MAX_TYPED_BYTES = 512
NO_KEY_FOUND = (
    "If cryptsetup found no key for the passphrase, check the keyboard layout and Caps Lock, then "
    "start again."
)
UUID_LINE = re.compile(r"^UUID:[ \t]*(.*)$", re.MULTILINE)
UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


def is_luks(path: str) -> bool:
    return runner.succeeds(["cryptsetup", "isLuks", path], sudo=True)


def luks_uuid(partition_path: str) -> str:
    dump = runner.output(["cryptsetup", "luksDump", partition_path], sudo=True)
    line = UUID_LINE.search(dump)
    if line is None or not UUID.fullmatch(line[1]):
        raise LimError(f"The LUKS header of {partition_path} holds no valid UUID.")
    return line[1]


def opens_with(partition_path: str, key: Path) -> bool:
    tested = runner.run(
        ["cryptsetup", "open", "--test-passphrase", "--key-file", str(key), partition_path],
        sudo=True,
        check=False,
    )
    if tested.returncode not in (0, WRONG_KEY):
        raise LimError(f"cryptsetup could not test the key file {key} on {partition_path}.")
    return tested.returncode == 0


def ask_new_passphrase(use: str) -> str:
    ui.info("lim does not save this passphrase and cannot find it out again. Keep it safe.")
    while True:
        passphrase = ui.ask_new_secret(
            f"New passphrase of the disk ({use}):",
            "Repeat the passphrase of the disk:",
            required=True,
        )
        if len(passphrase.encode()) <= MAX_TYPED_BYTES:
            return passphrase
        ui.ask_again(
            f"This passphrase is longer than {MAX_TYPED_BYTES} bytes. cryptsetup would not accept "
            "it when you type it later, so take a shorter one."
        )


def new_secret() -> str:
    return secrets.token_urlsafe(KEY_BYTES * 3 // 4)


def _create_key_file(key: Path, secret: str) -> None:
    ui.info(f"Creating the key file {key}...")
    runner.run(["install", "-d", "-m", "0700", str(key.parent)], sudo=True)
    descriptor = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write(secret)
    runner.sync_disks()


def add_key(partition_path: str, key: Path, secret: str) -> None:
    _create_key_file(key, secret)
    ui.info(f"Adding it to {partition_path}; cryptsetup asks for a passphrase of that disk now.")
    descriptor = os.memfd_create(key.name)
    with os.fdopen(descriptor, "w") as memory:
        memory.write(secret)
        memory.flush()
        runner.run(
            ["cryptsetup", "luksAddKey", partition_path, runner.opened(descriptor)],
            sudo=True,
            error_msg=f"{partition_path} got no new key. {NO_KEY_FOUND}",
        )
    if not opens_with(partition_path, key):
        raise LimError(f"The new key file {key} does not open {partition_path}.")
    if key.read_bytes() != secret.encode():
        raise LimError(f"Another program replaced the new key file {key}.")


def drop_key(partition_path: str, uuid: str, key: Path, secret: str) -> None:
    if luks_uuid(partition_path) != uuid:
        raise LimError(f"{partition_path} is another disk now")
    removed = runner.run(
        ["cryptsetup", "luksRemoveKey", "--key-file=-", partition_path],
        input_text=secret,
        sudo=True,
        check=False,
    )
    if removed.returncode not in (0, WRONG_KEY):
        raise LimError(f"cryptsetup could not remove the key slot from {partition_path}")
    if key.exists() and secret.encode().startswith(key.read_bytes()):
        key.unlink()
