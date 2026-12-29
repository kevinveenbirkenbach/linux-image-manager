import hashlib
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from lim.core.device import Device
from tests.e2e._dialog import Step

MIB = 1024 * 1024
TOOL_TIMEOUT_SECONDS = 120
THROWAWAY_LUKS_PHRASE = "lim-e2e-luks-phrase"
GPT_ONE_PARTITION_INPUT = "g\nn\n\n\n\nw\n"
ROOT_TOOLS = (
    "losetup",
    "cryptsetup",
    "mkfs.btrfs",
    "btrfs",
    "fdisk",
    "blkid",
    "lsblk",
    "dd",
    "mount",
    "umount",
    "findmnt",
    "wipefs",
    "udevadm",
)

MEDIA = Path("/media")
PAYLOAD_NAME = "payload.txt"
LUKS_FLAGS = ("--batch-mode", "--pbkdf", "pbkdf2", "--pbkdf-force-iterations", "1000")

ROOT_STORAGE = [
    pytest.mark.e2e_root,
    pytest.mark.skipif(
        os.geteuid() != 0 or any(shutil.which(tool) is None for tool in ROOT_TOOLS),
        reason=f"needs root and {', '.join(ROOT_TOOLS)}",
    ),
]
BOOT_STORAGE = [*ROOT_STORAGE, pytest.mark.usefixtures("boot_registry")]
ADD_KEY = "Running: cryptsetup luksAddKey"
OPEN = "Running: cryptsetup luksOpen"


@dataclass(frozen=True)
class Drive:
    device: Device

    @property
    def partition_path(self) -> str:
        return self.device.partition(1)


def run(argv: list[str], *, stdin_text: str | None) -> subprocess.CompletedProcess:
    done = subprocess.run(
        argv,
        input=stdin_text,
        capture_output=True,
        text=True,
        check=False,
        timeout=TOOL_TIMEOUT_SECONDS,
    )
    print(done.stderr, end="")
    done.check_returncode()
    return done


def attempt(argv: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        argv, capture_output=True, text=True, check=False, timeout=TOOL_TIMEOUT_SECONDS
    )


def sparse(path: Path, size_mib: int) -> Path:
    with path.open("wb") as handle:
        handle.truncate(size_mib * MIB)
    return path


def attach(backing: Path, *, partscan: bool) -> Drive:
    argv = ["losetup", "--find", "--show"]
    if partscan:
        argv.append("--partscan")
    device_path = run([*argv, str(backing)], stdin_text=None).stdout.strip()
    try:
        run(["udevadm", "settle"], stdin_text=None)
    except subprocess.SubprocessError:
        attempt(["losetup", "--detach", device_path])
        raise
    return Drive(Device(Path(device_path).name))


def detach(drive: Drive) -> None:
    run(["udevadm", "settle"], stdin_text=None)
    run(["losetup", "--detach", drive.device.path], stdin_text=None)


def plug_in(drive: Drive, backing: Path) -> None:
    run(["losetup", "--partscan", drive.device.path, str(backing)], stdin_text=None)
    run(["udevadm", "settle"], stdin_text=None)


def swap(drive: Drive, backing: Path) -> None:
    detach(drive)
    plug_in(drive, backing)


def mappings(drive: Drive) -> list[str]:
    tree = attempt(["lsblk", "-nrpo", "NAME,TYPE", drive.device.path]).stdout
    pairs = (line.split() for line in tree.splitlines())
    return [Path(name).name for name, kind in pairs if kind == "crypt"]


def nodes(drive: Drive) -> list[str]:
    return run(["lsblk", "-nrpo", "NAME", drive.device.path], stdin_text=None).stdout.split()


def head(device_path: str) -> bytes:
    with Path(device_path).open("rb") as handle:
        return handle.read(MIB)


def overwrite_head(device_path: str, content: bytes) -> None:
    with Path(device_path).open("r+b") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())
    run(["udevadm", "settle"], stdin_text=None)


def lasting_name(luks_path: str) -> str:
    return f"encrypteddrive-{blkid(luks_path, 'UUID')}"


def mapper_path(name: str) -> str:
    return f"/dev/mapper/{name}"


def mounts_of(name: str) -> list[str]:
    report = attempt(["findmnt", "-rno", "TARGET", "--source", mapper_path(name)]).stdout
    return report.split()


def close_all(drives: list[Drive]) -> None:
    opened = [name for drive in drives for name in mappings(drive)]
    for name in opened:
        for mount_point in mounts_of(name):
            attempt(["umount", mount_point])
    for name in opened:
        attempt(["cryptsetup", "close", name])


def release_all(drives: list[Drive], folders: set[Path]) -> None:
    close_all(drives)
    for drive in drives:
        attempt(["losetup", "--detach", drive.device.path])
    for folder in set(MEDIA.glob("encrypteddrive-*")) - folders:
        folder.rmdir()
    attempt(["btrfs", "device", "scan", "--forget"])


def partition(drive: Drive) -> None:
    run(["fdisk", drive.device.path], stdin_text=GPT_ONE_PARTITION_INPUT)
    run(["udevadm", "settle"], stdin_text=None)


def luks_format(device_path: str) -> None:
    run(
        ["cryptsetup", "luksFormat", *LUKS_FLAGS, device_path],
        stdin_text=f"{THROWAWAY_LUKS_PHRASE}\n",
    )


def luks_open(device_path: str, mapper_name: str) -> None:
    run(["cryptsetup", "open", device_path, mapper_name], stdin_text=f"{THROWAWAY_LUKS_PHRASE}\n")


def opens(device_path: str, phrase: str) -> bool:
    argv = ["cryptsetup", "open", "--test-passphrase", device_path]
    done = subprocess.run(argv, input=phrase.encode(), check=False, timeout=TOOL_TIMEOUT_SECONDS)
    return done.returncode == 0


def unlocks_with_keyfile(device_path: str, keyfile: Path) -> bool:
    argv = ["cryptsetup", "open", "--test-passphrase", "--key-file", str(keyfile), device_path]
    return attempt(argv).returncode == 0


def key_slots(device_path: str) -> int:
    dump = run(["cryptsetup", "luksDump", device_path], stdin_text=None).stdout
    keyslots = dump.partition("Keyslots:")[2].partition("Tokens:")[0]
    return sum(1 for line in keyslots.splitlines() if line.endswith(": luks2"))


def written_on(name: str) -> str:
    return f"written on {name}\n"


def fill(luks_paths: list[str], payload: str, *, profile: str) -> str:
    names = [f"lim-e2e-{Path(path).name}" for path in luks_paths]
    for path, name in zip(luks_paths, names, strict=True):
        luks_open(path, name)
    mappers = [mapper_path(name) for name in names]
    run(["mkfs.btrfs", "-q", "-m", profile, "-d", profile, *mappers], stdin_text=None)
    uuid = blkid(mappers[0], "UUID")
    folder = Path(run(["mktemp", "-d"], stdin_text=None).stdout.strip())
    run(["mount", mappers[0], str(folder)], stdin_text=None)
    (folder / PAYLOAD_NAME).write_text(payload)
    run(["umount", str(folder)], stdin_text=None)
    folder.rmdir()
    for name in names:
        run(["cryptsetup", "close", name], stdin_text=None)
    return uuid


def blkid(path: str, tag: str) -> str:
    return run(["blkid", "-s", tag, "-o", "value", path], stdin_text=None).stdout.strip()


def table_rows(path: Path) -> list[list[str]]:
    return [
        line.split()
        for line in path.read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def select(target: Drive) -> Step:
    return Step("its device name", target.device.name)


def confirm(target: Drive) -> Step:
    return Step("Type the device name", target.device.name)


def passphrase_after(marker: str) -> Step:
    return Step(marker, THROWAWAY_LUKS_PHRASE)


def new_passphrase() -> list[Step]:
    questions = ("New passphrase of the disk", "Repeat the passphrase of the disk")
    return [passphrase_after(question) for question in questions]
