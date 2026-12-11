import pytest

from lim.core.errors import LimError
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.update import backup
from lim.image.initramfs.update import run as boot_update
from tests.unit.image.initramfs.boot_update_image import (
    NEW_KEY,
    build_image,
    digest,
    make_options,
)


class TestRollback:
    def test_failed_rebuild_restores_the_backup(self, tmp_path, home, fake_runner):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        keys = backend.authorized_keys_path(session.root_mount_path)
        original = digest(keys)
        new_key = tmp_path / "new.pub"
        new_key.write_text(f"{NEW_KEY}\n")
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

    @pytest.mark.usefixtures("home", "fake_runner")
    def test_os_error_during_update_restores_the_backup(self, tmp_path, monkeypatch):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        keys = backend.authorized_keys_path(session.root_mount_path)
        original = digest(keys)
        new_key = tmp_path / "new.pub"
        new_key.write_text(f"{NEW_KEY}\n")

        def broken(_root):
            raise OSError("disk full")

        monkeypatch.setattr(backend, "rebuild_initramfs", broken)
        with pytest.raises(LimError, match="restored the backup"):
            boot_update.update_image(make_options(authorized_keys=(new_key,)), session, backend)
        assert digest(keys) == original

    @pytest.mark.usefixtures("home")
    def test_failed_rebuild_restores_a_tree_with_symlinks(self, tmp_path, fake_runner):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        link = session.root_mount_path / "etc/ssh/moduli.link"
        link.symlink_to("moduli")
        fake_runner.failures.add("update-initramfs")
        with pytest.raises(LimError, match="restored the backup"):
            boot_update.update_image(make_options(), session, backend)
        assert str(link.readlink()) == "moduli"

    @pytest.mark.usefixtures("home", "fake_runner")
    def test_failed_update_restores_a_symlink_it_replaced(self, tmp_path, monkeypatch):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        link = session.root_mount_path / "etc/ssh/moduli.link"
        link.symlink_to("moduli")

        def replace_then_fail(_root):
            link.unlink()
            link.write_text("regular file\n")
            raise OSError("rebuild failed")

        monkeypatch.setattr(backend, "rebuild_initramfs", replace_then_fail)
        with pytest.raises(LimError, match="restored the backup"):
            boot_update.update_image(make_options(), session, backend)
        assert str(link.readlink()) == "moduli"
