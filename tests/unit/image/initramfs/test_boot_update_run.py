import json
import os
import shutil

import pytest

from lim.core import device as device_module
from lim.core import system
from lim.core.device import Device
from lim.core.errors import LimError
from lim.core.readonly import READ_ONLY_MOUNT_OPTIONS
from lim.image import crossarch
from lim.image.initramfs import keygen
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.initramfs.update import backup, files
from lim.image.initramfs.update import run as boot_update
from lim.image.security import hostkeys, unlock
from tests.unit.image.initramfs.boot_update_image import (
    DISK_UUID,
    HOST_KEY,
    build_image,
    digest,
    make_options,
    new_key_file,
    recorded_image,
    stub_new_onion,
)


class TestUpdateImage:
    @pytest.mark.usefixtures("home")
    def test_second_run_changes_nothing(self, tmp_path, fake_runner):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        root, boot = session.root_mount_path, session.boot_mount_path
        watched = [root / "etc/crypttab", root / "etc/fstab", boot / "cmdline.txt"]
        before = [digest(path) for path in watched]
        onion = (root / keygen.ONION_STAGING_DIR / "hostname").read_text()
        for _ in range(2):
            boot_update.update_image(make_options(), session, backend)
        assert [digest(path) for path in watched] == before
        assert (root / keygen.ONION_STAGING_DIR / "hostname").read_text() == onion
        assert files.report(backend, root, make_options()) is True
        assert len(fake_runner.find("update-initramfs", "-u")) == 2

    @pytest.mark.usefixtures("fake_runner")
    def test_underscore_hostname_names_the_backup(self, tmp_path, home):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        (session.root_mount_path / "etc/hostname").write_text("my_host\n")
        boot_update.update_image(make_options(), session, backend)
        assert (home / backup.BACKUPS_SUBPATH / "my_host").is_dir()

    @pytest.mark.usefixtures("fake_runner")
    def test_path_like_hostname_is_refused_before_any_backup(self, tmp_path, home):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        (session.root_mount_path / "etc/hostname").write_text("../x\n")
        with pytest.raises(LimError, match="no valid hostname"):
            boot_update.update_image(make_options(), session, backend)
        assert not (home / backup.BACKUPS_SUBPATH).exists()

    @pytest.mark.usefixtures("fake_runner")
    def test_rotate_onion_rewrites_the_record(self, tmp_path, home, monkeypatch):
        backend, session = recorded_image(tmp_path, home, "/k")
        stub_new_onion(monkeypatch, "fresh.onion")
        boot_update.update_image(make_options(rotate_onion=True), session, backend)
        record = json.loads((unlock.records_dir(home) / "pi.json").read_text())
        assert record["target"] == "fresh.onion"
        assert record["key"] == "/k"
        assert record["unlock_command"] == "cryptroot-unlock"
        assert record["luks_uuid"] == DISK_UUID

    @pytest.mark.usefixtures("fake_runner")
    def test_record_of_another_disk_is_refused_before_any_backup(self, tmp_path, home):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        record = {"target": "other.onion", "key": "/k", "luks_uuid": "disk-b"}
        unlock.save_record(home, os.getuid(), os.getgid(), "pi", record)
        with pytest.raises(LimError, match="belongs to the disk with LUKS UUID disk-b"):
            boot_update.update_image(make_options(rotate_onion=True), session, backend)
        assert not (home / backup.BACKUPS_SUBPATH).exists()
        assert json.loads((unlock.records_dir(home) / "pi.json").read_text()) == record

    @pytest.mark.usefixtures("fake_runner")
    def test_replacing_keys_saves_the_new_identity(self, tmp_path, home, monkeypatch):
        backend, session = recorded_image(tmp_path, home, "/home/op/old")
        new_key = new_key_file(tmp_path)
        stub_new_onion(monkeypatch, "unused.onion")
        options = make_options(authorized_keys=(new_key,), replace_authorized_keys=True)
        boot_update.update_image(options, session, backend)
        record = json.loads((unlock.records_dir(home) / "pi.json").read_text())
        assert record["key"] == str(tmp_path / "new")

    @pytest.mark.usefixtures("fake_runner")
    def test_failed_pin_is_reported_as_an_error(self, tmp_path, home, monkeypatch):
        backend, session = recorded_image(tmp_path, home, "/k")
        stub_new_onion(monkeypatch, "fresh.onion")
        monkeypatch.setattr(backend, "host_public_keys", lambda _root: [HOST_KEY])

        def unwritable(*_args):
            raise OSError("read-only home")

        monkeypatch.setattr(hostkeys, "pin", unwritable)
        with pytest.raises(LimError, match="host key pin failed"):
            boot_update.update_image(make_options(rotate_onion=True), session, backend)

    @pytest.mark.usefixtures("home")
    def test_refresh_leaves_the_installed_tor_packages_alone(self, tmp_path, fake_runner):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        boot_update.update_image(make_options(), session, backend)
        assert fake_runner.find("apt-get") == []

    @pytest.mark.usefixtures("fake_runner")
    def test_rotate_onion_without_tor_is_refused(self, tmp_path, home):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        for _, target, _ in backend.tor_files(session.root_mount_path):
            target.unlink()
        with pytest.raises(LimError, match="--add-tor-unlock"):
            boot_update.update_image(make_options(rotate_onion=True), session, backend)
        assert not (home / backup.BACKUPS_SUBPATH).exists()

    @pytest.mark.usefixtures("fake_runner")
    def test_lost_onion_copy_is_refused_before_any_backup(self, tmp_path, home, monkeypatch):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        shutil.rmtree(session.root_mount_path / keygen.ONION_STAGING_DIR)
        monkeypatch.setattr(keygen, "generate_onion_keys", lambda _root: pytest.fail("keygen"))
        with pytest.raises(LimError, match="--rotate-onion"):
            boot_update.update_image(make_options(), session, backend)
        assert not (home / backup.BACKUPS_SUBPATH).exists()

    @pytest.mark.usefixtures("home", "fake_runner")
    def test_refresh_keeps_a_removed_mkinitcpio_tor_hook_out(self, tmp_path):
        backend = MkinitcpioBackend()
        session = build_image(tmp_path, InitramfsToolsBackend())
        root = session.root_mount_path
        conf = root / "etc/mkinitcpio.conf"
        conf.write_text("HOOKS=(base netconf dropbear encryptssh)\n")
        for source, target, _ in backend.tor_files(root):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())
        before = digest(conf)
        boot_update.update_image(make_options(), session, backend)
        assert digest(conf) == before
        assert backend.tor_boot_enabled(root) is False

    @pytest.mark.usefixtures("fake_runner")
    def test_rotate_host_keys_repins_the_new_keys(self, tmp_path, home, monkeypatch):
        backend = MkinitcpioBackend()
        session = build_image(tmp_path, InitramfsToolsBackend())
        root = session.root_mount_path
        (root / "etc/mkinitcpio.conf").write_text("HOOKS=(base netconf tor dropbear encryptssh)\n")
        for source, target, _ in backend.tor_files(root):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())
        (root / "etc/ssh/ssh_host_ecdsa_key.pub").write_text("ecdsa-sha2-nistp256 AAAAold\n")
        stub_new_onion(monkeypatch, "unused.onion")

        def regenerate(*_args, **_kwargs):
            (root / "etc/ssh/ssh_host_ecdsa_key.pub").write_text(f"{HOST_KEY}\n")

        monkeypatch.setattr("lim.image.session.chroot_run", regenerate)
        boot_update.update_image(make_options(rotate_host_keys=True), session, backend)
        pinned = (home / hostkeys.KNOWN_HOSTS_SUBPATH).read_text()
        assert pinned == f"{hostkeys.host_key_alias('pi')} {HOST_KEY}\n"


def _tree_digest(path):
    return {str(entry): digest(entry) for entry in sorted(path.rglob("*")) if entry.is_file()}


def _plugged_device(monkeypatch, mount_folders):
    monkeypatch.setattr(system, "is_root", lambda: True)
    monkeypatch.setattr(device_module, "select_unmounted_device", lambda: Device("sda"))
    monkeypatch.setattr(boot_update.ImageSession, "make_working_folder", lambda _self: None)
    monkeypatch.setattr(boot_update.ImageSession, "make_mount_folders", mount_folders)


class TestRunBootUpdate:
    def test_replace_without_keys_is_refused_before_any_device(self, monkeypatch):
        monkeypatch.setattr(device_module, "select_unmounted_device", lambda: pytest.fail("device"))
        with pytest.raises(LimError, match="needs at least one"):
            boot_update.run_boot_update(make_options(replace_authorized_keys=True))

    def test_non_luks_root_is_refused_before_decrypting(self, monkeypatch, fake_runner):
        _plugged_device(monkeypatch, lambda _self: None)
        fake_runner.outputs["TYPE"] = "ext4"
        with pytest.raises(LimError, match="not a lim-encrypted image"):
            boot_update.run_boot_update(make_options())
        assert fake_runner.find("cryptsetup") == []

    def test_check_reports_and_writes_nothing(self, monkeypatch, fake_runner, tmp_path):
        backend = InitramfsToolsBackend()
        image = build_image(tmp_path, backend)
        (image.root_mount_path / "usr/bin").mkdir(parents=True)
        (image.root_mount_path / "usr/bin/env").write_bytes(
            b"\x7fELF" + bytes([2, 1]) + bytes(12) + (183).to_bytes(2, "little") + bytes(44)
        )
        backend.tor_files(image.root_mount_path)[0][1].write_text("old hook\n")

        def mount_folders(session):
            session.root_mount_path = image.root_mount_path
            session.boot_mount_path = image.boot_mount_path

        architectures = []
        _plugged_device(monkeypatch, mount_folders)
        monkeypatch.setattr(crossarch, "ensure_ready", architectures.append)
        fake_runner.outputs["dumpe2fs"] = "Filesystem features:      has_journal extent"
        fake_runner.outputs["mapper"] = "ext4"
        fake_runner.outputs["/dev/sda1 -s TYPE"] = "vfat"
        fake_runner.outputs["TYPE"] = "crypto_LUKS"
        before = _tree_digest(tmp_path)
        with pytest.raises(SystemExit) as excinfo:
            boot_update.run_boot_update(make_options(check=True))
        assert excinfo.value.code == 1
        assert architectures == []
        assert len(fake_runner.find("cryptsetup", "--readonly", "luksOpen")) == 1
        mounts = [command[2:4] for command in fake_runner.commands() if command[0] == "mount"]
        assert mounts == [
            ["-o", READ_ONLY_MOUNT_OPTIONS["vfat"]],
            ["-o", READ_ONLY_MOUNT_OPTIONS["ext4"]],
        ]
        assert _tree_digest(tmp_path) == before
