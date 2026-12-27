import json
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from lim.core import luks, runner, system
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
    label: str
    tags: tuple[str, ...]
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
        return [*self.tags, *self.paths] if self.total > 1 else [*self.paths, *self.tags]

    def _fstab_rows(self) -> list[list[str]]:
        return tables.fstab_rows(tables.read(luks.FSTAB_PATH), self.sources())

    def in_fstab(self) -> bool:
        return bool(self._fstab_rows())

    def named_only_by_label(self) -> str:
        rows = tables.fstab_lines(tables.read(luks.FSTAB_PATH))
        by_label = [row for row in rows if self.label and tables.label_of(row) == self.label]
        if self.in_fstab() or not by_label:
            return ""
        intro = (
            f"{luks.FSTAB_PATH} names a file system by the label this disk has. Several disks can "
            "have the same label, so lim neither uses nor changes such a line. If it is the line "
            f"of this disk, write UUID={self.uuid} as its first field; if it is the line of "
            "another disk, write the UUID of the file system on that disk there:"
        )
        return "\n".join([intro, *(" ".join(row) for row in by_label)])

    def mount_options(self) -> list[str]:
        rows = self._fstab_rows()
        return tables.mount_options(rows[0]) if rows else [*UNREGISTERED_OPTIONS]

    def mount_path(self) -> str:
        rows = self._fstab_rows()
        if rows:
            return tables.unescaped(rows[0][1])
        if self.total > 1:
            return mount_path_of(f"{NAME_PREFIX}{self.uuid}")
        return mount_path_of(Path(self.paths[0]).name)


def _tag(mapper_path: str, tag: str) -> str:
    command = ["blkid", "-p", "-s", tag, "-o", "value", mapper_path]
    return runner.output(command, sudo=True, check=False)


def _real(paths: Iterable[str]) -> set[str]:
    return {os.path.realpath(path) for path in paths}


def _tags(volume: Filesystem) -> tuple[str, ...]:
    devices = _real(volume.paths)
    links = [str(link) for link in tables.DISK_LINKS.glob("by-id/*")]
    return (
        f"UUID={volume.uuid}",
        str(tables.DISK_LINKS / "by-uuid" / volume.uuid),
        *(link for link in links if _real([link]) <= devices),
    )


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


def _unmounted(alone: Filesystem, total: int, listed: list[str]) -> Filesystem:
    others = tuple(path for path in listed if not _real([path]) & _real(alone.paths))
    fitting = all(map(_encrypted, others)) and len(others) < len(listed) <= total
    if fitting and not any(_mounted_volume_from_kernel(path)[0] for path in others):
        return replace(alone, total=total, paths=tuple(listed))
    return replace(alone, strangers=others)


def volume_on(mapper_path: str) -> Filesystem:
    uuid = _tag(mapper_path, "UUID")
    alone = Filesystem(uuid, "", (), BTRFS, 1, (mapper_path,), (), ())
    mounted_total, paths = _mounted_volume_from_kernel(mapper_path)
    if mounted_total:
        mount_points = _mount_points(BTRFS, paths)
        return replace(alone, total=mounted_total, paths=paths, mount_points=mount_points)
    kind = _tag(mapper_path, "TYPE")
    if kind != BTRFS:
        return replace(alone, kind=kind, mount_points=_mount_points(kind, alone.paths))
    system.require_tools(BTRFS)
    report = runner.output(["btrfs", "filesystem", "show", mapper_path], sudo=True, check=False)
    _, named, disks = report.rpartition(f"uuid: {uuid}")
    total = re.search(r"Total devices (\d+)", disks)
    listed = DEVICE_LINE.findall(disks)
    if named and total and listed:
        return _unmounted(alone, int(total[1]), listed)
    raise LimError(f"btrfs does not say which disks belong to {mapper_path}.")


def inspect(mapper_path: str) -> Filesystem:
    volume = volume_on(mapper_path)
    return replace(volume, label=_tag(mapper_path, "LABEL"), tags=_tags(volume))


def to_mount(mapper_path: str) -> Filesystem:
    volume = inspect(mapper_path)
    if _tag(mapper_path, "USAGE") != "filesystem" or not (volume.uuid and volume.kind):
        raise LimError(f"lim found no file system on {mapper_path} that it can mount.")
    if volume.strangers:
        raise LimError(
            f"{mapper_path} is no part of the volume on {', '.join(volume.strangers)}, which has "
            "the same btrfs UUID: one is a copy of the other, or a RAID1 runs without this disk. "
            'Unmount and close the other disk first ("lim --type umount" if it is encrypted, else '
            "unplug it too), then start again."
        )
    return volume
