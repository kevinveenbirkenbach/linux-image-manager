import contextlib
import subprocess
from collections.abc import Iterator
from pathlib import Path

PROBE_ATTEMPTS = 4
BLKID_NOTHING_FOUND = 2


def run(argv: list[str], stdin: bytes | None) -> subprocess.CompletedProcess:
    return subprocess.run(argv, input=stdin, capture_output=True, check=False)


def value(argv: list[str]) -> str:
    return subprocess.run(argv, capture_output=True, text=True, check=True).stdout.strip()


def _collides(device: str) -> bool:
    return device in Path("/proc/self/mounts").read_text()


def _release(device: str) -> None:
    listing = run(["lsblk", "-nrpo", "NAME,TYPE", device], None).stdout.decode()
    children = [line.split() for line in reversed(listing.splitlines())]
    for name, _kind in children:
        run(["umount", "--all-targets", "-R", "-l", name], None)
    for name, kind in children:
        if kind == "crypt":
            run(["cryptsetup", "close", name], None)
    run(["losetup", "-d", device], None)


@contextlib.contextmanager
def loop_device(backing: Path, size: int) -> Iterator[str]:
    with backing.open("wb") as handle:
        handle.truncate(size)
    with attached_loop(backing) as device:
        yield device


@contextlib.contextmanager
def attached_loop(backing: Path) -> Iterator[str]:
    attached: list[str] = []
    try:
        for _ in range(PROBE_ATTEMPTS):
            attached.append(value(["losetup", "--find", "--show", "--partscan", str(backing)]))
            if not _collides(attached[-1]):
                break
        else:
            msg = f"every probed loop device collides with a mounted one: {attached}"
            raise RuntimeError(msg)
        value(["udevadm", "settle"])
        yield attached[-1]
    finally:
        for device in attached:
            _release(device)


def copy_sparse(source: Path, target: Path) -> None:
    subprocess.run(["cp", "--sparse=always", str(source), str(target)], check=True)


def loops_on(path: Path) -> list[str]:
    listing = run(
        ["losetup", "--list", "--noheadings", "--output", "NAME", "--associated", str(path)],
        None,
    )
    return listing.stdout.decode().split()


def detach_backed_by(path: Path) -> None:
    for device in loops_on(path):
        _release(device)


def is_untouched(device: str) -> bool:
    return run(["blkid", "-p", device], None).returncode == BLKID_NOTHING_FOUND


def is_luks(device: str) -> bool:
    return run(["cryptsetup", "isLuks", device], None).returncode == 0


def uuid(device: str) -> str:
    return value(["blkid", "-s", "UUID", "-o", "value", device])


@contextlib.contextmanager
def mounted_with(options: str, device: str, mountpoint: Path) -> Iterator[Path]:
    mountpoint.mkdir(parents=True, exist_ok=True)
    subprocess.run(["mount", "-o", options, device, str(mountpoint)], check=True)
    try:
        yield mountpoint
    finally:
        run(["umount", str(mountpoint)], None)


@contextlib.contextmanager
def mounted(device: str, mountpoint: Path) -> Iterator[Path]:
    with mounted_with("ro", device, mountpoint) as folder:
        yield folder


@contextlib.contextmanager
def unlocked(partition: str, passphrase: str, name: str) -> Iterator[str]:
    argv = ["cryptsetup", "open", "--type", "luks", "--key-file", "-", partition, name]
    run(argv, passphrase.encode()).check_returncode()
    try:
        yield f"/dev/mapper/{name}"
    finally:
        run(["cryptsetup", "close", name], None)
