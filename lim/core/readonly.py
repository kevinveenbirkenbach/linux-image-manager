import re

from lim.core import device, runner
from lim.core.errors import LimError

READ_ONLY_MOUNT_OPTIONS = {
    "ext2": "ro",
    "ext3": "ro,noload",
    "ext4": "ro,noload",
    "btrfs": "ro,nologreplay",
}
EXT_JOURNALED = ("ext3", "ext4")
EXT_NEEDS_RECOVERY = re.compile(r"^Filesystem features:.*\bneeds_recovery\b", re.MULTILINE)
BTRFS_PENDING_LOG = re.compile(r"^log_root\s+[1-9]", re.MULTILINE)


def root_mount_options(path: str) -> str:
    root_type = device.blkid_value(path, "TYPE")
    if root_type not in READ_ONLY_MOUNT_OPTIONS:
        raise LimError(
            f"Cannot mount the root (filesystem type {root_type!r}) read-only without a "
            f"journal replay; supported: {', '.join(READ_ONLY_MOUNT_OPTIONS)}."
        )
    if _replay_pending(path, root_type):
        raise LimError(
            f"The {root_type} root was not cleanly unmounted: its journal still waits for a "
            "replay, so a read-only view would show its contents before recovery. Repair "
            "the filesystem (fsck or a normal mount) before checking it."
        )
    return READ_ONLY_MOUNT_OPTIONS[root_type]


def _replay_pending(path: str, root_type: str) -> bool:
    if root_type in EXT_JOURNALED:
        header = runner.output(["dumpe2fs", "-h", path], sudo=True)
        return EXT_NEEDS_RECOVERY.search(header) is not None
    if root_type == "btrfs":
        superblock = runner.output(["btrfs", "inspect-internal", "dump-super", path], sudo=True)
        return BTRFS_PENDING_LOG.search(superblock) is not None
    return False
