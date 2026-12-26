import json
import os
import shutil

import pytest

from lim.core.errors import LimError
from lim.image.initramfs import keygen
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.update import backup, files
from lim.image.initramfs.update import run as boot_update
from lim.image.security import hostkeys, unlock
from lim.image.security.tang.options import NO_TANG
from tests.unit.image.initramfs.boot_update_image import (
    DISK_UUID,
    HOST_KEY,
    build_image,
    digest,
    make_options,
    mkinitcpio_image,
    new_key_file,
    recorded_image,
    stub_new_onion,
)


def _assert_lost_onion_refused(home, monkeypatch, backend, session):
    shutil.rmtree(session.root_mount_path / keygen.ONION_STAGING_DIR)
    monkeypatch.setattr(keygen, "generate_onion_keys", lambda _root: pytest.fail("keygen"))
    with pytest.raises(LimError, match="--rotate-onion"):
        boot_update.update_image(make_options(), session, backend, NO_TANG)
    assert not (home / backup.BACKUPS_SUBPATH).exists()


class TestUpdateImage:
    @pytest.mark.usefixtures("home")
    def test_second_run_changes_nothing(self, tmp_path, fake_runner):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        root, boot = session.root_mount_path, session.boot_mount_path
        host_key = root / "etc/dropbear/initramfs/dropbear_ed25519_host_key"
        host_key.write_bytes(b"dropbear host key")
        watched = [root / "etc/crypttab", root / "etc/fstab", boot / "cmdline.txt", host_key]
        before = [digest(path) for path in watched]
        onion = (root / keygen.ONION_STAGING_DIR / "hostname").read_text()
        for _ in range(2):
            boot_update.update_image(make_options(), session, backend, NO_TANG)
        assert [digest(path) for path in watched] == before
        assert (root / keygen.ONION_STAGING_DIR / "hostname").read_text() == onion
        assert files.report(backend, root, root / "boot", make_options()) is True
        assert len(fake_runner.find("update-initramfs", "-u")) == 2

    @pytest.mark.usefixtures("fake_runner")
    def test_underscore_hostname_names_the_backup(self, tmp_path, home):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        (session.root_mount_path / "etc/hostname").write_text("my_host\n")
        boot_update.update_image(make_options(), session, backend, NO_TANG)
        assert (home / backup.BACKUPS_SUBPATH / "my_host").is_dir()

    @pytest.mark.usefixtures("fake_runner")
    def test_path_like_hostname_is_refused_before_any_backup(self, tmp_path, home):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        (session.root_mount_path / "etc/hostname").write_text("../x\n")
        with pytest.raises(LimError, match="no valid hostname"):
            boot_update.update_image(make_options(), session, backend, NO_TANG)
        assert not (home / backup.BACKUPS_SUBPATH).exists()

    @pytest.mark.usefixtures("fake_runner")
    def test_rotate_onion_rewrites_the_record(self, tmp_path, home, monkeypatch):
        backend, session = recorded_image(tmp_path, home, "/k")
        stub_new_onion(monkeypatch, "fresh.onion")
        boot_update.update_image(make_options(rotate_onion=True), session, backend, NO_TANG)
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
            boot_update.update_image(make_options(rotate_onion=True), session, backend, NO_TANG)
        assert not (home / backup.BACKUPS_SUBPATH).exists()
        assert json.loads((unlock.records_dir(home) / "pi.json").read_text()) == record

    @pytest.mark.usefixtures("fake_runner")
    def test_replacing_keys_saves_the_new_identity(self, tmp_path, home, monkeypatch):
        backend, session = recorded_image(tmp_path, home, "/home/op/old")
        new_key = new_key_file(tmp_path)
        stub_new_onion(monkeypatch, "unused.onion")
        options = make_options(authorized_keys=(new_key,), replace_authorized_keys=True)
        boot_update.update_image(options, session, backend, NO_TANG)
        record = json.loads((unlock.records_dir(home) / "pi.json").read_text())
        assert record["key"] == str(tmp_path / "new")

    @pytest.mark.usefixtures("fake_runner")
    @pytest.mark.parametrize(
        "case",
        [
            (OSError("read-only home"), LimError, "host key pin failed"),
            (KeyboardInterrupt(), KeyboardInterrupt, None),
        ],
    )
    def test_failed_pin_is_reported_after_the_resolver_is_restored(
        self, tmp_path, home, monkeypatch, case
    ):
        error, raised, match = case
        backend, session = recorded_image(tmp_path, home, "/k")
        stub_new_onion(monkeypatch, "fresh.onion")
        monkeypatch.setattr(backend, "host_public_keys", lambda _root: [HOST_KEY])
        restored = []
        monkeypatch.setattr(backup, "restore_resolver", lambda *args: restored.append(args))

        def fail(*_args):
            raise error

        monkeypatch.setattr(hostkeys, "pin", fail)
        with pytest.raises(raised, match=match):
            boot_update.update_image(make_options(rotate_onion=True), session, backend, NO_TANG)
        assert len(restored) == 1

    @pytest.mark.usefixtures("home")
    def test_refresh_leaves_the_installed_tor_packages_alone(self, tmp_path, fake_runner):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        boot_update.update_image(make_options(), session, backend, NO_TANG)
        assert fake_runner.find("apt-get") == []

    @pytest.mark.usefixtures("fake_runner")
    def test_rotate_onion_without_tor_is_refused(self, tmp_path, home):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        for _, target, _ in backend.tor_files(session.root_mount_path):
            target.unlink()
        with pytest.raises(LimError, match="--add-tor-unlock"):
            boot_update.update_image(make_options(rotate_onion=True), session, backend, NO_TANG)
        assert not (home / backup.BACKUPS_SUBPATH).exists()

    @pytest.mark.usefixtures("fake_runner")
    def test_lost_onion_copy_is_refused_before_any_backup(self, tmp_path, home, monkeypatch):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        _assert_lost_onion_refused(home, monkeypatch, backend, session)

    @pytest.mark.usefixtures("fake_runner")
    def test_hooked_tor_without_its_files_and_onion_copy_is_refused(
        self, tmp_path, home, monkeypatch
    ):
        backend, session = mkinitcpio_image(tmp_path)
        for _, target, _ in backend.tor_files(session.root_mount_path):
            target.unlink()
        _assert_lost_onion_refused(home, monkeypatch, backend, session)

    @pytest.mark.usefixtures("fake_runner")
    def test_symlinked_ssh_directory_is_refused_before_any_backup(self, tmp_path, home):
        backend, session = mkinitcpio_image(tmp_path)
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "ssh_host_rsa_key").write_bytes(b"host")
        ssh = session.root_mount_path / "etc/ssh"
        shutil.rmtree(ssh)
        ssh.symlink_to(outside)
        options = make_options(rotate_host_keys=True, rotate_system_host_keys=True)
        with pytest.raises(LimError, match="Refusing to follow the symlink"):
            boot_update.update_image(options, session, backend, NO_TANG)
        assert (outside / "ssh_host_rsa_key").read_bytes() == b"host"
        assert not (home / backup.BACKUPS_SUBPATH).exists()

    @pytest.mark.usefixtures("home", "fake_runner")
    def test_refresh_keeps_a_removed_mkinitcpio_tor_hook_out(self, tmp_path):
        backend, session = mkinitcpio_image(tmp_path)
        root = session.root_mount_path
        conf = root / "etc/mkinitcpio.conf"
        conf.write_text("HOOKS=(base netconf dropbear encryptssh)\n")
        before = digest(conf)
        boot_update.update_image(make_options(), session, backend, NO_TANG)
        assert digest(conf) == before
        assert backend.tor_boot_enabled(root) is False

    @pytest.mark.usefixtures("fake_runner")
    def test_rotating_shared_host_keys_with_both_flags_repins_them(
        self, tmp_path, home, monkeypatch
    ):
        backend, session = mkinitcpio_image(tmp_path)
        root = session.root_mount_path
        (root / "etc/ssh/ssh_host_ecdsa_key.pub").write_text("ecdsa-sha2-nistp256 AAAAold\n")
        stub_new_onion(monkeypatch, "unused.onion")

        def regenerate(*_args, **_kwargs):
            (root / "etc/ssh/ssh_host_ecdsa_key.pub").write_text(f"{HOST_KEY}\n")

        monkeypatch.setattr("lim.image.session.chroot_run", regenerate)
        options = make_options(rotate_host_keys=True, rotate_system_host_keys=True)
        boot_update.update_image(options, session, backend, NO_TANG)
        pinned = (home / hostkeys.KNOWN_HOSTS_SUBPATH).read_text().splitlines()
        assert pinned == [
            f"{hostkeys.host_key_alias('pi')} {HOST_KEY}",
            f"{hostkeys.system_host_key_alias('pi')} {HOST_KEY}",
        ]

    @pytest.mark.usefixtures("fake_runner")
    def test_shared_host_key_rotation_without_the_system_flag_is_refused(
        self, tmp_path, home, monkeypatch
    ):
        backend, session = mkinitcpio_image(tmp_path)
        key = session.root_mount_path / "etc/ssh/ssh_host_ecdsa_key.pub"
        key.write_text("ecdsa-sha2-nistp256 AAAAold\n")
        before = digest(key)
        monkeypatch.setattr("lim.image.session.chroot_run", lambda *_a, **_k: pytest.fail("chroot"))
        with pytest.raises(LimError, match="--rotate-system-host-keys"):
            boot_update.update_image(make_options(rotate_host_keys=True), session, backend, NO_TANG)
        assert digest(key) == before
        assert not (home / backup.BACKUPS_SUBPATH).exists()

    @pytest.mark.usefixtures("fake_runner", "home")
    def test_unshared_host_key_rotation_needs_no_system_flag(self, tmp_path, monkeypatch):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        rotated = []
        monkeypatch.setattr(backend, "rotate_host_keys", rotated.append)
        stub_new_onion(monkeypatch, "unused.onion")
        boot_update.update_image(make_options(rotate_host_keys=True), session, backend, NO_TANG)
        assert rotated == [session.root_mount_path]
