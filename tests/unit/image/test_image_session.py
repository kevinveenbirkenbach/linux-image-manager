from pathlib import Path

import pytest

from lim.core import fsutil, runner
from lim.core.device import Device
from lim.core.errors import LimError
from lim.core.readonly import READ_ONLY_MOUNT_OPTIONS
from lim.image.session import ImageSession


def test_partition_paths_for_sd_card():
    session = ImageSession(Device("mmcblk0"))
    assert session.boot_partition_path == "/dev/mmcblk0p1"
    assert session.root_partition_path == "/dev/mmcblk0p2"
    assert session.root_mapper_path == "/dev/mmcblk0p2"


def test_decrypt_root_on_luks_partition(fake_runner):
    fake_runner.outputs["-s TYPE"] = "crypto_LUKS"
    fake_runner.outputs["-s UUID"] = "uuid-1"
    session = ImageSession(Device("sda"))
    session.decrypt_root()
    assert session.root_mapper_name == "linux-image-manager-uuid-1"
    assert session.root_mapper_path == "/dev/mapper/linux-image-manager-uuid-1"
    assert len(fake_runner.find("cryptsetup", "luksOpen", "/dev/sda2")) == 1


def test_decrypt_root_skips_plain_partition(fake_runner):
    fake_runner.outputs["-s TYPE"] = "ext4"
    session = ImageSession(Device("sda"))
    session.decrypt_root()
    assert session.root_mapper_name is None
    assert session.root_mapper_path == "/dev/sda2"
    assert fake_runner.find("cryptsetup") == []


def _read_only_mounts(fake_runner, tmp_path, boot_type, root_type):
    fake_runner.outputs["/dev/sda1 -s TYPE"] = boot_type
    fake_runner.outputs["/dev/sda2 -s TYPE"] = root_type
    session = ImageSession(Device("sda"))
    session.working_folder = tmp_path
    session.boot_mount_path = tmp_path / "boot"
    session.root_mount_path = tmp_path / "root"
    session.mount_partitions_read_only()
    return [command[1:3] for command in fake_runner.commands() if command[0] == "mount"]


@pytest.mark.parametrize("root_type", sorted(READ_ONLY_MOUNT_OPTIONS))
def test_read_only_mount_skips_the_journal_replay(tmp_path, fake_runner, root_type):
    fake_runner.outputs["dumpe2fs"] = "Filesystem features:      has_journal extent"
    fake_runner.outputs["dump-super"] = "log_root\t\t\t0"
    mounts = _read_only_mounts(fake_runner, tmp_path, "vfat", root_type)
    assert mounts == [
        ["-o", READ_ONLY_MOUNT_OPTIONS["vfat"]],
        ["-o", READ_ONLY_MOUNT_OPTIONS[root_type]],
    ]
    assert "ro" in READ_ONLY_MOUNT_OPTIONS[root_type].split(",")


@pytest.mark.parametrize(
    ("root_type", "probe", "superblock"),
    [
        ("ext4", "dumpe2fs", "Filesystem features:      has_journal extent needs_recovery"),
        ("ext3", "dumpe2fs", "Filesystem features:      has_journal needs_recovery"),
        ("btrfs", "dump-super", "log_root\t\t\t30539776"),
    ],
)
def test_read_only_mount_refuses_an_unreplayed_journal(
    tmp_path, fake_runner, root_type, probe, superblock
):
    fake_runner.outputs[probe] = superblock
    with pytest.raises(LimError, match="not cleanly unmounted"):
        _read_only_mounts(fake_runner, tmp_path, "vfat", root_type)
    assert [command for command in fake_runner.commands() if command[0] == "mount"] == []


def test_read_only_mount_refuses_an_unreplayed_boot_journal(tmp_path, fake_runner):
    fake_runner.outputs["dumpe2fs"] = "Filesystem features:      has_journal needs_recovery"
    fake_runner.outputs["dump-super"] = "log_root\t\t\t0"
    with pytest.raises(LimError, match="/dev/sda1 was not cleanly unmounted"):
        _read_only_mounts(fake_runner, tmp_path, "ext4", "btrfs")
    assert [command for command in fake_runner.commands() if command[0] == "mount"] == []


@pytest.mark.parametrize(
    ("root_type", "probe", "report"),
    [
        ("ext4", "dumpe2fs", "Dateisystemmerkmale:      has_journal needs_recovery"),
        ("btrfs", "dump-super", ""),
    ],
)
def test_read_only_mount_refuses_an_unrecognized_probe_report(
    tmp_path, fake_runner, root_type, probe, report
):
    fake_runner.outputs[probe] = report
    with pytest.raises(LimError, match="Cannot tell"):
        _read_only_mounts(fake_runner, tmp_path, "vfat", root_type)
    assert [command for command in fake_runner.commands() if command[0] == "mount"] == []


@pytest.mark.parametrize(
    ("root_type", "probe", "superblock"),
    [
        ("ext4", "dumpe2fs", "Filesystem features:      has_journal extent dir_index"),
        ("btrfs", "dump-super", "log_root\t\t\t0"),
    ],
)
def test_read_only_mount_accepts_a_clean_journal(
    tmp_path, fake_runner, root_type, probe, superblock
):
    fake_runner.outputs[probe] = superblock
    assert len(_read_only_mounts(fake_runner, tmp_path, "vfat", root_type)) == 2


def test_read_only_mount_refuses_a_root_it_cannot_keep_unchanged(tmp_path, fake_runner):
    with pytest.raises(LimError, match="xfs"):
        _read_only_mounts(fake_runner, tmp_path, "vfat", "xfs")
    assert [command for command in fake_runner.commands() if command[0] == "mount"] == []


@pytest.fixture
def mounted(monkeypatch):
    monkeypatch.setattr(fsutil, "may_be_mounted", lambda _path: True)


@pytest.mark.usefixtures("mounted")
def test_destructor_unmounts_everything_despite_failures(tmp_path, fake_runner):
    session = ImageSession(Device("sda"))
    session.working_folder = tmp_path
    session.boot_mount_path = tmp_path / "boot"
    session.root_mount_path = tmp_path / "root"
    session.mount_chroot_binds()
    fake_runner.failures.add("umount")

    with pytest.raises(LimError, match="/dev/sda is still mounted"):
        session.destructor()

    umounted = [cmd[-1] for cmd in fake_runner.find("umount")]
    root = str(session.root_mount_path)
    assert umounted == [
        f"{root}/dev/pts",
        f"{root}/proc",
        f"{root}/sys",
        f"{root}/dev",
        f"{root}/boot",
        root,
        str(session.boot_mount_path),
    ]
    removed = [cmd[-1] for cmd in fake_runner.find("rmdir")]
    assert removed == [root, str(session.boot_mount_path), str(tmp_path)]


@pytest.mark.usefixtures("mounted")
def test_destructor_leaves_binds_alone_that_lim_never_mounted(tmp_path, fake_runner):
    session = ImageSession(Device("sda"))
    session.boot_mount_path = tmp_path / "boot"
    session.root_mount_path = tmp_path / "root"
    session.destructor()
    umounted = [cmd[-1] for cmd in fake_runner.find("umount")]
    assert umounted == [str(session.root_mount_path), str(session.boot_mount_path)]


def test_chroot_binds_refuse_an_image_symlink(tmp_path, fake_runner):
    session = ImageSession(Device("sda"))
    session.boot_mount_path = tmp_path / "boot"
    session.root_mount_path = tmp_path / "root"
    session.root_mount_path.mkdir()
    (session.root_mount_path / "dev").symlink_to("/dev")
    with pytest.raises(LimError, match="symlink"):
        session.mount_chroot_binds()
    assert fake_runner.find("mount") == []
    assert session.mounted_binds == []


@pytest.mark.usefixtures("mounted")
def test_cleanup_unmounts_the_boot_bind_it_mounted(tmp_path, fake_runner):
    session = ImageSession(Device("sda"))
    session.boot_mount_path = tmp_path / "boot"
    session.root_mount_path = tmp_path / "root"
    (session.root_mount_path / "boot").mkdir(parents=True)
    session.mount_chroot_binds()
    (session.root_mount_path / "boot/firmware").mkdir()
    session.destructor()
    umounted = [cmd[-1] for cmd in fake_runner.find("umount")]
    assert f"{session.root_mount_path}/boot" in umounted
    assert f"{session.root_mount_path}/boot/firmware" not in umounted


def test_destructor_closes_luks_mapper(fake_runner):
    fake_runner.outputs["-s TYPE"] = "crypto_LUKS"
    fake_runner.outputs["-s UUID"] = "uuid-1"
    session = ImageSession(Device("sda"))
    session.decrypt_root()
    session.destructor()
    assert len(fake_runner.find("luksClose", "linux-image-manager-uuid-1")) == 1


def test_destructor_leaves_a_mapping_alone_that_this_session_failed_to_open(fake_runner):
    fake_runner.outputs["-s TYPE"] = "crypto_LUKS"
    fake_runner.outputs["-s UUID"] = "uuid-1"
    fake_runner.failures.add("luksOpen")
    session = ImageSession(Device("sda"))
    with pytest.raises(LimError):
        session.decrypt_root()
    session.destructor()
    assert fake_runner.find("luksClose") == []


@pytest.mark.parametrize("opens_first", [True, False])
def test_an_interrupted_unlock_is_closed_only_when_it_took_effect(
    fake_runner, monkeypatch, opens_first
):
    fake_runner.outputs["-s TYPE"] = "crypto_LUKS"
    fake_runner.outputs["-s UUID"] = "uuid-1"
    opened = []

    def interrupted(cmd, **options):
        if "luksOpen" in cmd:
            opened.append(opens_first)
            raise KeyboardInterrupt
        return fake_runner.run(cmd, **options)

    monkeypatch.setattr(runner, "run", interrupted)
    mapper = "/dev/mapper/linux-image-manager-uuid-1"
    monkeypatch.setattr(Path, "exists", lambda path: str(path) == mapper and any(opened))
    session = ImageSession(Device("sda"))
    with pytest.raises(KeyboardInterrupt):
        session.decrypt_root()
    session.destructor()
    assert len(fake_runner.find("luksClose", "linux-image-manager-uuid-1")) == int(opens_first)


def test_boot_bind_target_bookworm_uses_boot_firmware(tmp_path):
    session = ImageSession(Device("sda"))
    session.root_mount_path = tmp_path
    (tmp_path / "boot/firmware").mkdir(parents=True)
    assert session.boot_bind_target() == f"{tmp_path}/boot/firmware"


def test_boot_bind_target_legacy_uses_boot(tmp_path):
    session = ImageSession(Device("sda"))
    session.root_mount_path = tmp_path
    (tmp_path / "boot").mkdir()
    assert session.boot_bind_target() == f"{tmp_path}/boot"
