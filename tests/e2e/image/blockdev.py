import contextlib
import subprocess
from collections.abc import Iterator
from pathlib import Path

PROBE_ATTEMPTS = 4
BLKID_NOTHING_FOUND = 2
MOUNTPOINT_FIELD = 2


def run(argv: list[str], stdin: bytes | None) -> subprocess.CompletedProcess:
    return subprocess.run(argv, input=stdin, capture_output=True, check=False)


def value(argv: list[str]) -> str:
    return subprocess.run(argv, capture_output=True, text=True, check=True).stdout.strip()


def _collides(device: str) -> bool:
    return device in Path("/proc/self/mounts").read_text()


def _release(device: str) -> None:
    listing = run(["lsblk", "-nrpo", "NAME,TYPE,MOUNTPOINT", device], None).stdout.decode()
    children = [line.split() for line in reversed(listing.splitlines())]
    for fields in children:
        if len(fields) > MOUNTPOINT_FIELD:
            run(["umount", "-R", "-l", fields[MOUNTPOINT_FIELD]], None)
    for fields in children:
        if fields[1:2] == ["crypt"]:
            run(["cryptsetup", "close", fields[0]], None)
    run(["losetup", "-d", device], None)


@contextlib.contextmanager
def loop_device(backing: Path, size: int) -> Iterator[str]:
    with backing.open("wb") as handle:
        handle.truncate(size)
    attached: list[str] = []
    try:
        for _ in range(PROBE_ATTEMPTS):
            attached.append(value(["losetup", "--find", "--show", "--partscan", str(backing)]))
            if not _collides(attached[-1]):
                break
        else:
            msg = f"every probed loop device collides with a mounted one: {attached}"
            raise RuntimeError(msg)
        for spare in attached[:-1]:
            run(["losetup", "-d", spare], None)
        yield attached[-1]
    finally:
        for device in attached:
            _release(device)


def detach_backed_by(path: Path) -> None:
    listing = run(
        ["losetup", "--list", "--noheadings", "--output", "NAME", "--associated", str(path)],
        None,
    )
    for line in listing.stdout.decode().splitlines():
        _release(line.strip())


def is_untouched(device: str) -> bool:
    return run(["blkid", "-p", device], None).returncode == BLKID_NOTHING_FOUND


def is_luks(device: str) -> bool:
    return run(["cryptsetup", "isLuks", device], None).returncode == 0


def uuid(device: str) -> str:
    return value(["blkid", "-s", "UUID", "-o", "value", device])


@contextlib.contextmanager
def mounted(device: str, mountpoint: Path) -> Iterator[Path]:
    mountpoint.mkdir(parents=True, exist_ok=True)
    subprocess.run(["mount", "-o", "ro", device, str(mountpoint)], check=True)
    try:
        yield mountpoint
    finally:
        run(["umount", str(mountpoint)], None)


@contextlib.contextmanager
def unlocked(partition: str, passphrase: str, name: str) -> Iterator[str]:
    subprocess.run(
        ["cryptsetup", "open", "--type", "luks", "--key-file", "-", partition, name],
        input=passphrase.encode(),
        check=True,
    )
    try:
        yield f"/dev/mapper/{name}"
    finally:
        run(["cryptsetup", "close", name], None)
