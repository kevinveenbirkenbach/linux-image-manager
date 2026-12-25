from pathlib import Path

import pytest

from lim.core import device, luks
from lim.core.device import Device
from lim.storage import common, encrypt, filesystem, lock, single_drive, tables

NO_SUID = ["-o", "nosuid,nodev"]
SINGLE_UUID = "aaaaaaaa-0000-4000-8000-000000000001"
FIRST_UUID = "aaaaaaaa-0000-4000-8000-00000000000a"
SECOND_UUID = "aaaaaaaa-0000-4000-8000-00000000000b"
PHRASE = "correct horse"
DISKS = {"/dev/sdb1": SINGLE_UUID, "/dev/sdb": FIRST_UUID, "/dev/sdc": SECOND_UUID}


def btrfs_says(fake_runner, report: str) -> None:
    fake_runner.outputs["blkid -p -s TYPE"] = "btrfs"
    fake_runner.outputs["filesystem show"] = report


@pytest.fixture(autouse=True)
def lock_path(monkeypatch, tmp_path_factory):
    monkeypatch.setattr(lock, "LOCK_PATH", tmp_path_factory.mktemp("lock") / "lock")


@pytest.fixture
def registry(monkeypatch, tmp_path):
    folder = tmp_path / "etc"
    folder.mkdir()
    monkeypatch.setattr(luks, "CRYPTTAB_PATH", folder / "crypttab")
    monkeypatch.setattr(luks, "FSTAB_PATH", folder / "fstab")
    monkeypatch.setattr(luks, "LUKS_KEY_DIRECTORY", folder / "luks-keys")
    return folder


@pytest.fixture
def keys_that_open(monkeypatch):
    monkeypatch.setattr(single_drive, "opened_by_its_key", lambda row, _path: row is not None)


@pytest.fixture
def media(monkeypatch, tmp_path):
    folder = tmp_path / "media"
    monkeypatch.setattr(common, "MOUNT_ROOT", folder)
    return folder


@pytest.fixture
def mapped(monkeypatch, tmp_path):
    folder = tmp_path / "sys-block"
    monkeypatch.setattr(device, "SYS_BLOCK_PATH", folder)

    def add(name: str, uuid: str) -> None:
        mapping = folder / f"dm-{name}/dm"
        mapping.mkdir(parents=True)
        (mapping / "name").write_text(f"{name}\n")
        (mapping / "uuid").write_text(f"CRYPT-LUKS2-{uuid.replace('-', '')}-{name}\n")

    return add


@pytest.fixture(autouse=True)
def mounted_volume(monkeypatch, tmp_path_factory):
    folder = tmp_path_factory.mktemp("sys-fs-btrfs")
    (folder / "features").mkdir()
    monkeypatch.setattr(filesystem, "MOUNTED_VOLUMES", folder)

    def add(*paths: str, total: int) -> None:
        volume = folder / f"volume-of-{Path(paths[0]).name}"
        for number, path in enumerate(paths):
            mapping = volume / f"devices/dm-{number}/dm"
            mapping.mkdir(parents=True)
            (mapping / "name").write_text(f"{Path(path).name}\n")
        for devid in range(1, total + 1):
            (volume / f"devinfo/{devid}").mkdir(parents=True)

    return add


@pytest.fixture(autouse=True)
def disk_link(monkeypatch, tmp_path):
    folder = tmp_path / "dev-disk"
    monkeypatch.setattr(tables, "DISK_LINKS", folder)

    def add(name: str, device_path: str) -> None:
        link = folder / name
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(device_path)

    return add


@pytest.fixture
def block_devices(monkeypatch, fake_runner, registry, media, mapped):
    monkeypatch.setattr(device, "is_block_device", lambda path: True)
    monkeypatch.setattr(Device, "optimal_blocksize", property(lambda _self: "4096"))
    monkeypatch.setattr(encrypt, "first_bytes", lambda path: b"")
    fake_runner.outputs["luksDump /dev/sdb1"] = f"UUID: {DISKS['/dev/sdb1']}"
    fake_runner.outputs["luksDump /dev/sdb"] = f"UUID: {DISKS['/dev/sdb']}"
    fake_runner.outputs["luksDump /dev/sdc"] = f"UUID: {DISKS['/dev/sdc']}"
    fake_runner.outputs["blkid -p -s UUID"] = "fs-uuid"
    fake_runner.outputs["blkid -p -s TYPE"] = "ext4"
    fake_runner.outputs["blkid -p -s USAGE"] = "filesystem"
    fake_runner.outputs["findmnt -vlJo"] = '{"filesystems": []}'
    fake_runner.outputs["-nrpso TYPE /dev/mapper/encrypteddrive-"] = "crypt\npart\ndisk"
    fake_runner.outputs["-nrpso TYPE /dev/mapper/the-original"] = "crypt\npart\ndisk"
    fake_runner.outputs["-nrpso TYPE /dev/mapper/group-volume"] = "lvm\npart\ndisk"


@pytest.fixture
def one_disk(fake_runner, block_devices):
    fake_runner.success_by_fragment["isLuks /dev/sdb1"] = True
    luks.LUKS_KEY_DIRECTORY.mkdir()


@pytest.fixture
def staging(monkeypatch, tmp_path, fake_runner):
    folder = tmp_path / "lim-mount-x"
    fake_runner.success_by_fragment[f"mountpoint -q {folder}"] = True

    def mkdtemp(**_options):
        folder.mkdir(mode=0o700)
        return str(folder)

    monkeypatch.setattr(common.tempfile, "mkdtemp", mkdtemp)
    monkeypatch.setattr("lim.core.system.real_user", lambda: "owner")
    return str(folder)
