import json
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from lim.core import luks, runner
from lim.core.errors import LimError
from lim.storage import tables
from lim.storage.common import MAPPER_FOLDER, NAME_PREFIX, mount_path_of

DEVICE_LINE = re.compile(r"^\s*devid\s.*\spath (/\S+)$", re.MULTILINE)
BTRFS = "btrfs"
NTFS_DRIVERS = ("ntfs3", "fuseblk")
MOUNTED_VOLUMES = Path("/sys/fs/btrfs")
UNREGISTERED_OPTIONS = ("nosuid", "nodev")


@dataclass(frozen=True)
class Filesystem:
    uuid: str
    kind: str
    total: int
    paths: tuple[str, ...]
    mount_points: tuple[str, ...]
    strangers: tuple[str, ...]

    @property
    def complete(self) -> bool:
        return len(self.paths) >= self.total

    def scan(self) -> None:
        if self.total > 1:
            runner.run(["btrfs", "device", "scan", *self.paths], sudo=True)

    def sources(self) -> list[str]:
        by_uuid = f"UUID={self.uuid}"
        return [by_uuid, *self.paths] if self.total > 1 else [*self.paths, by_uuid]

    def _registered(self) -> list[list[str]]:
        return tables.fstab_rows(tables.read(luks.FSTAB_PATH), self.sources())

    def mount_options(self) -> list[str]:
        registered = self._registered()
        return tables.mount_options(registered[0]) if registered else [*UNREGISTERED_OPTIONS]

    def mount_path(self) -> str:
        registered = self._registered()
        if registered:
            return tables.unescaped(registered[0][1])
        if self.total > 1:
            return mount_path_of(f"{NAME_PREFIX}{self.uuid}")
        return mount_path_of(Path(self.paths[0]).name)


def _tag(mapper_path: str, tag: str) -> str:
    return runner.output(["blkid", "-p", "-s", tag, "-o", "value", mapper_path], sudo=True)


def _real(paths: Iterable[str]) -> set[str]:
    return {os.path.realpath(path) for path in paths}


def _mount_points(kind: str, paths: tuple[str, ...]) -> tuple[str, ...]:
    table = runner.output(["findmnt", "-vlJo", "SOURCE,TARGET,FSTYPE"])
    devices = _real(paths)
    return tuple(
        mount["target"]
        for mount in json.loads(table)["filesystems"]
        if mount["fstype"] in (kind, *NTFS_DRIVERS) and os.path.realpath(mount["source"]) in devices
    )


def _device_path(member: Path) -> str:
    name = member / "dm/name"
    return f"{MAPPER_FOLDER}{name.read_text().strip()}" if name.is_file() else f"/dev/{member.name}"


def _mounted_volume_from_kernel(path: str) -> tuple[int, tuple[str, ...]]:
    for devices in MOUNTED_VOLUMES.glob("*/devices"):
        paths = tuple(_device_path(member) for member in devices.iterdir())
        if _real([path]) <= _real(paths):
            return len(list(devices.with_name("devinfo").iterdir())), paths
    return 0, ()


def _encrypted(path: str) -> bool:
    return "crypt" in runner.output(["lsblk", "-nrpso", "TYPE", path], check=False).split()


def _unmounted(uuid: str, mapper_path: str, total: int, listed: list[str]) -> Filesystem:
    others = tuple(path for path in listed if not _real([path]) & _real([mapper_path]))
    fitting = all(map(_encrypted, others)) and len(others) < len(listed) <= total
    if fitting and not any(_mounted_volume_from_kernel(path)[0] for path in others):
        return Filesystem(uuid, BTRFS, total, tuple(listed), (), ())
    return Filesystem(uuid, BTRFS, 1, (mapper_path,), (), others)


def inspect(mapper_path: str) -> Filesystem:
    uuid = _tag(mapper_path, "UUID")
    mounted_total, paths = _mounted_volume_from_kernel(mapper_path)
    if mounted_total:
        mount_points = _mount_points(BTRFS, paths)
        return Filesystem(uuid, BTRFS, mounted_total, paths, mount_points, ())
    report = runner.output(["btrfs", "filesystem", "show", mapper_path], sudo=True, check=False)
    _, named, disks = report.rpartition(f"uuid: {uuid}")
    total = re.search(r"Total devices (\d+)", disks)
    listed = DEVICE_LINE.findall(disks)
    if named and total and listed:
        return _unmounted(uuid, mapper_path, int(total[1]), listed)
    kind = _tag(mapper_path, "TYPE")
    if kind == BTRFS:
        raise LimError(f"btrfs does not say which disks belong to {mapper_path}.")
    return Filesystem(uuid, kind, 1, (mapper_path,), _mount_points(kind, (mapper_path,)), ())


def to_mount(mapper_path: str) -> Filesystem:
    if _tag(mapper_path, "USAGE") != "filesystem":
        raise LimError(f"{mapper_path} holds no file system.")
    volume = inspect(mapper_path)
    if volume.strangers:
        raise LimError(
            f"{mapper_path} is no part of the volume on {', '.join(volume.strangers)}, which has "
            "the same btrfs UUID: one is a copy of the other, or a RAID1 runs without this disk. "
            'Unmount and close the other disk first ("lim --type umount" if it is encrypted, else '
            "unplug it too), then start again."
        )
    return volume
