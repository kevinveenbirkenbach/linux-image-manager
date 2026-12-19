import shutil
from pathlib import Path

import pytest

from lim import packages
from lim.core.errors import LimError
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.update import backup
from lim.image.initramfs.update import run as boot_update
from tests.unit.image.initramfs.boot_update_image import (
    build_image,
    digest,
    image_with_new_key,
    make_options,
    mkinitcpio_image,
)


class TestRollback:
    def test_restore_refuses_a_symlinked_parent(self, tmp_path, home):
        backend, session = mkinitcpio_image(tmp_path)
        ssh = session.root_mount_path / "etc/ssh"
        (ssh / "ssh_host_rsa_key").write_bytes(b"old")
        extra = backend.shared_host_key_paths()
        backup_dir = backup.create(backup.offline_parent(home, "pi"), session, extra)
        outside = tmp_path / "outside"
        outside.mkdir()
        shutil.rmtree(ssh)
        ssh.symlink_to(outside)
        with pytest.raises(LimError, match="Refusing to follow the symlink"):
            backup.restore(backup_dir, session, extra)
        assert list(outside.iterdir()) == []

    def test_failed_rebuild_restores_the_backup(self, tmp_path, home, fake_runner):
        backend, session, keys, new_key = image_with_new_key(tmp_path)
        original = digest(keys)
        fake_runner.failures.add("update-initramfs")
        with pytest.raises(LimError, match="restored the backup") as excinfo:
            boot_update.update_image(make_options(authorized_keys=(new_key,)), session, backend)
        assert digest(keys) == original
        backup_dir = home / backup.BACKUPS_SUBPATH / "pi"
        (stamp,) = backup_dir.iterdir()
        assert str(stamp) in str(excinfo.value)
        assert stamp.stat().st_mode & 0o777 == 0o700
        assert (stamp / "boot/initramfs8").read_bytes() == b"old initramfs"

    @pytest.mark.usefixtures("home")
    def test_failed_rebuild_removes_files_the_update_added(self, tmp_path, fake_runner):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        added = [target for _, target, _ in backend.tor_files(session.root_mount_path)]
        for target in added:
            target.unlink()
        fake_runner.failures.add("update-initramfs")
        with pytest.raises(LimError, match="restored the backup"):
            boot_update.update_image(make_options(add_tor_unlock=True), session, backend)
        assert [target for target in added if target.exists()] == []

    @pytest.mark.usefixtures("home")
    def test_failed_first_install_names_the_packages_it_left(
        self, tmp_path, fake_runner, monkeypatch, capsys
    ):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        for _, target, _ in backend.tor_files(session.root_mount_path):
            target.unlink()
        *missing, present = packages.get_packages(backend.tor_package_collection())
        fake_runner.outputs[f"Status-Status}} {present}"] = "installed"

        def rebuild(_root):
            capsys.readouterr()
            raise OSError("rebuild failed")

        monkeypatch.setattr(backend, "rebuild_initramfs", rebuild)
        with pytest.raises(LimError, match="restored the backup"):
            boot_update.update_image(make_options(add_tor_unlock=True), session, backend)
        (install,) = [command for command in fake_runner.find("apt-get") if "install" in command]
        assert present not in install
        assert set(missing) <= set(install)
        reported = set(capsys.readouterr().out.split())
        assert set(missing) <= reported
        assert present not in reported

    def test_default_update_keeps_the_ssh_host_keys_out_of_the_backup(
        self, tmp_path, home, fake_runner
    ):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        host_key = session.root_mount_path / "etc/ssh/ssh_host_ed25519_key"
        host_key.write_bytes(b"running system key")
        original = digest(host_key)
        fake_runner.failures.add("update-initramfs")
        with pytest.raises(LimError, match="restored the backup"):
            boot_update.update_image(make_options(), session, backend)
        (stamp,) = (home / backup.BACKUPS_SUBPATH / "pi").iterdir()
        assert not (stamp / "root/etc/ssh").exists()
        assert digest(host_key) == original

    @pytest.mark.usefixtures("fake_runner")
    def test_host_key_rotation_backs_up_and_restores_only_the_rotated_keys(
        self, tmp_path, home, monkeypatch
    ):
        backend, session = mkinitcpio_image(tmp_path)
        root = session.root_mount_path
        rotated = [root / relative for relative in backend.shared_host_key_paths()]
        kept = root / "etc/ssh/ssh_host_ed25519_key"
        for key in [*rotated, kept]:
            key.write_bytes(b"old")

        def chroot(_root, argv, **_options):
            if argv[0] == "mkinitcpio":
                raise LimError("rebuild failed")
            for key in rotated:
                key.write_bytes(b"new")

        monkeypatch.setattr("lim.image.session.chroot_run", chroot)
        options = make_options(rotate_host_keys=True, rotate_system_host_keys=True)
        with pytest.raises(LimError, match="restored the backup"):
            boot_update.update_image(options, session, backend)
        (stamp,) = (home / backup.BACKUPS_SUBPATH / "pi").iterdir()
        saved = {path.name for path in (stamp / "root/etc/ssh").iterdir()}
        assert saved == {key.name for key in rotated}
        assert [key.read_bytes() for key in [*rotated, kept]] == [b"old"] * (len(rotated) + 1)

    @pytest.mark.usefixtures("home", "fake_runner")
    def test_os_error_during_update_restores_the_backup(self, tmp_path, monkeypatch):
        backend, session, keys, new_key = image_with_new_key(tmp_path)
        original = digest(keys)

        def broken(_root):
            raise OSError("disk full")

        monkeypatch.setattr(backend, "rebuild_initramfs", broken)
        with pytest.raises(LimError, match="restored the backup"):
            boot_update.update_image(make_options(authorized_keys=(new_key,)), session, backend)
        assert digest(keys) == original

    @pytest.mark.usefixtures("home")
    @pytest.mark.parametrize("links_look_mounted", [False, True])
    def test_failed_rebuild_restores_a_tree_with_symlinks(
        self, tmp_path, fake_runner, monkeypatch, links_look_mounted
    ):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        link = session.root_mount_path / "etc/initramfs-tools/modules.link"
        link.symlink_to("modules")
        monkeypatch.setattr(Path, "is_mount", lambda path: links_look_mounted and path.is_symlink())
        fake_runner.failures.add("update-initramfs")
        with pytest.raises(LimError, match="restored the backup"):
            boot_update.update_image(make_options(), session, backend)
        assert str(link.readlink()) == "modules"

    @pytest.mark.usefixtures("home", "fake_runner")
    def test_failed_update_restores_a_symlink_it_replaced(self, tmp_path, monkeypatch):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        link = session.root_mount_path / "etc/initramfs-tools/modules.link"
        link.symlink_to("modules")

        def replace_then_fail(_root):
            link.unlink()
            link.write_text("regular file\n")
            raise OSError("rebuild failed")

        monkeypatch.setattr(backend, "rebuild_initramfs", replace_then_fail)
        with pytest.raises(LimError, match="restored the backup"):
            boot_update.update_image(make_options(), session, backend)
        assert str(link.readlink()) == "modules"

    @pytest.mark.usefixtures("home", "fake_runner")
    def test_failed_update_keeps_the_restored_firmware_partition(self, tmp_path, monkeypatch):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        firmware = session.root_mount_path / "boot/firmware"
        firmware.mkdir()
        (firmware / "initramfs8").write_bytes(b"stale hidden copy")

        def bind():
            shutil.rmtree(firmware)
            shutil.copytree(session.boot_mount_path, firmware)
            session.boot_mount_path = firmware

        def rebuild(_root):
            (firmware / "initramfs8").write_bytes(b"new initramfs")
            raise OSError("rebuild failed")

        monkeypatch.setattr(session, "mount_chroot_binds", bind)
        monkeypatch.setattr(backend, "rebuild_initramfs", rebuild)
        monkeypatch.setattr(Path, "is_mount", lambda path: path == firmware)
        with pytest.raises(LimError, match="restored the backup"):
            boot_update.update_image(make_options(), session, backend)
        assert (firmware / "initramfs8").read_bytes() == b"old initramfs"

    @pytest.mark.usefixtures("home", "fake_runner")
    def test_cancelled_update_restores_the_backup_and_stays_cancelled(self, tmp_path, monkeypatch):
        backend, session, keys, new_key = image_with_new_key(tmp_path)
        original = digest(keys)

        def cancel(_root):
            raise KeyboardInterrupt

        monkeypatch.setattr(backend, "rebuild_initramfs", cancel)
        with pytest.raises(KeyboardInterrupt):
            boot_update.update_image(make_options(authorized_keys=(new_key,)), session, backend)
        assert digest(keys) == original

    @pytest.mark.usefixtures("fake_runner")
    def test_failed_restore_keeps_the_update_error_and_names_the_backup(
        self, tmp_path, home, monkeypatch
    ):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)

        def rebuild(_root):
            raise OSError("rebuild failed")

        def restore(_backup_dir, _session, _extra):
            raise OSError("restore failed")

        monkeypatch.setattr(backend, "rebuild_initramfs", rebuild)
        monkeypatch.setattr(backup, "restore", restore)
        with pytest.raises(LimError, match="restoring the backup failed too") as excinfo:
            boot_update.update_image(make_options(), session, backend)
        assert str(excinfo.value.__cause__) == "rebuild failed"
        assert str(home / backup.BACKUPS_SUBPATH / "pi") in str(excinfo.value)

    @pytest.mark.usefixtures("home", "fake_runner")
    def test_update_puts_the_image_resolver_back(self, tmp_path, monkeypatch):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        resolver = session.root_mount_path / "etc/resolv.conf"
        resolver.symlink_to("../run/systemd/resolve/stub-resolv.conf")

        def copy_host_resolver():
            resolver.unlink()
            resolver.write_text("nameserver 10.0.2.3\n")

        monkeypatch.setattr(session, "copy_resolv_conf", copy_host_resolver)
        boot_update.update_image(make_options(), session, backend)
        assert str(resolver.readlink()) == "../run/systemd/resolve/stub-resolv.conf"
