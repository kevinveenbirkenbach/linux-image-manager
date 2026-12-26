import hashlib
import re
import subprocess
from pathlib import Path

RANDOM_HOME = re.compile(rb"root-\w{10}")
BUILD_TIME = "etc/tor-clock-floor"
Entry = tuple[int, int, int, str]


def _named(name: str) -> str:
    return RANDOM_HOME.sub(b"root-home", name.encode()).decode()


def _content(path: Path) -> bytes:
    if path.is_symlink():
        return bytes(path.readlink())
    return path.read_bytes() if path.is_file() else b""


def entries(tree: Path) -> dict[str, Entry]:
    found = {}
    for path in sorted(tree.rglob("*")):
        status = path.lstat()
        digest = hashlib.sha256(RANDOM_HOME.sub(b"root-home", _content(path))).hexdigest()
        name = _named(str(path.relative_to(tree)))
        found[name] = (status.st_mode, status.st_uid, status.st_gid, digest)
    return found


def unpacked(initramfs: Path, folder: Path) -> Path:
    folder.mkdir(parents=True)
    subprocess.run(["bsdtar", "-xpf", str(initramfs), "-C", str(folder)], check=True)
    return folder


def initramfs_entries(initramfs: Path, folder: Path) -> dict[str, Entry]:
    found = entries(unpacked(initramfs, folder))
    del found[BUILD_TIME]
    return found
