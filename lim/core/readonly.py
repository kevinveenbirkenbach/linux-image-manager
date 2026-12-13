import re

from lim.core import device, runner
from lim.core.errors import LimError

READ_ONLY_MOUNT_OPTIONS = {
    "vfat": "ro",
    "ext2": "ro",
    "ext3": "ro,noload",
    "ext4": "ro,noload",
    "btrfs": "ro,nologreplay",
}
EXT_JOURNALED = ("ext3", "ext4")
EXT_FEATURES = re.compile(r"^Filesystem features:(.*)$", re.MULTILINE)
BTRFS_LOG_ROOT = re.compile(r"^log_root\s+(\d+)", re.MULTILINE)
C_LOCALE = ("env", "LC_ALL=C")


def read_only_mount_options(path: str) -> str:
    fs_type = device.blkid_value(path, "TYPE")
    if fs_type not in READ_ONLY_MOUNT_OPTIONS:
        raise LimError(
            f"Cannot mount {path} (filesystem type {fs_type!r}) read-only without a "
            f"journal replay; supported: {', '.join(READ_ONLY_MOUNT_OPTIONS)}."
        )
    if _replay_pending(path, fs_type):
        raise LimError(
            f"The {fs_type} filesystem on {path} was not cleanly unmounted: its journal "
            "still waits for a replay, so a read-only view would show its contents before "
            "recovery. Repair the filesystem (fsck or a normal mount) before checking it."
        )
    return READ_ONLY_MOUNT_OPTIONS[fs_type]


def _replay_pending(path: str, fs_type: str) -> bool:
    if fs_type in EXT_JOURNALED:
        return "needs_recovery" in _probe(["dumpe2fs", "-h", path], EXT_FEATURES).split()
    if fs_type == "btrfs":
        return int(_probe(["btrfs", "inspect-internal", "dump-super", path], BTRFS_LOG_ROOT)) != 0
    return False


def _probe(argv: list[str], line: re.Pattern[str]) -> str:
    report = runner.output([*C_LOCALE, *argv], sudo=True)
    match = line.search(report)
    if match is None:
        raise LimError(
            f"Cannot tell from '{' '.join(argv)}' whether the journal waits for a replay; "
            "refusing a read-only view that might show contents before recovery."
        )
    return match.group(1)
