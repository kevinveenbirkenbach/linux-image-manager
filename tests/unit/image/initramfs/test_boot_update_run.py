import hashlib
import json
import os
import pwd

import pytest

from lim.core import device as device_module
from lim.core import system
from lim.core.device import Device
from lim.core.errors import LimError
from lim.image import crossarch
from lim.image.initramfs import keygen
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.initramfs.update import backup, files
from lim.image.initramfs.update import run as boot_update
from lim.image.initramfs.update.options import BootUpdateOptions
from lim.image.security import hostkeys, unlock
from lim.image.session import ImageSession

OLD_KEY = "ssh-ed25519 AAAAold old@host"
NEW_KEY = "ssh-ed25519 AAAAnew new@host"
HOST_KEY = "ecdsa-sha2-nistp256 AAAAE2VjZHNh"


def _options(**flags):
    values = {
        "check": False,
        "add_tor_unlock": False,
        "authorized_keys": (),
        "replace_authorized_keys": False,
        "rotate_onion": False,
        "rotate_host_keys": False,
    }
    return BootUpdateOptions(**{**values, **flags})


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    owner = pwd.struct_passwd(("op", "x", os.getuid(), os.getgid(), "", str(home), "/bin/sh"))
    monkeypatch.setattr(system, "real_home", lambda: home)
    monkeypatch.setattr(system, "real_user", lambda: "op")
    monkeypatch.setattr(boot_update.pwd, "getpwnam", lambda _name: owner)
    return home


def _image(tmp_path, backend):
    session = ImageSession(Device("sda"))
    session.root_mount_path = tmp_path / "root"
    session.boot_mount_path = tmp_path / "boot"
    root = session.root_mount_path
    for directory in ("etc/initramfs-tools", "boot", "etc/ssh", keygen.ONION_STAGING_DIR):
        (root / directory).mkdir(parents=True)
    session.boot_mount_path.mkdir()
    (session.boot_mount_path / "cmdline.txt").write_text("root=/dev/mapper/x tor_ntp=1.1.1.1\n")
    (session.boot_mount_path / "initramfs8").write_bytes(b"old initramfs")
    (root / "etc/hostname").write_text("pi\n")
    (root / "etc/crypttab").write_text("x UUID=1 none luks,initramfs\n")
    (root / "etc/fstab").write_text("/dev/mapper/x / ext4 defaults 0 1\n")
    (root / keygen.ONION_STAGING_DIR / "hostname").write_text("keep.onion\n")
    for source, target, _ in backend.tor_files(root):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
    keys = backend.authorized_keys_path(root)
    keys.parent.mkdir(parents=True, exist_ok=True)
    keys.write_text(f"{OLD_KEY}\n")
    return session


def _new_onion(monkeypatch, address):
    def generate(root):
        hostname = root / keygen.ONION_STAGING_DIR / "hostname"
        if not hostname.is_file():
            hostname.parent.mkdir(parents=True, exist_ok=True)
            hostname.write_text(f"{address}\n")
        return hostname.read_text().strip()

    monkeypatch.setattr(keygen, "generate_onion_keys", generate)


class TestUpdateImage:
    @pytest.mark.usefixtures("home")
    def test_second_run_changes_nothing(self, tmp_path, fake_runner):
        backend = InitramfsToolsBackend()
        session = _image(tmp_path, backend)
        root, boot = session.root_mount_path, session.boot_mount_path
        watched = [root / "etc/crypttab", root / "etc/fstab", boot / "cmdline.txt"]
        before = [_sha(path) for path in watched]
        onion = (root / keygen.ONION_STAGING_DIR / "hostname").read_text()
        for _ in range(2):
            boot_update.update_image(_options(), session, backend)
        assert [_sha(path) for path in watched] == before
        assert (root / keygen.ONION_STAGING_DIR / "hostname").read_text() == onion
        assert files.report(backend, root, _options()) is True
        assert len(fake_runner.find("update-initramfs", "-u")) == 2

    def test_failed_rebuild_restores_the_backup(self, tmp_path, home, fake_runner):
        backend = InitramfsToolsBackend()
        session = _image(tmp_path, backend)
        keys = backend.authorized_keys_path(session.root_mount_path)
        original = _sha(keys)
        new_key = tmp_path / "new.pub"
        new_key.write_text(f"{NEW_KEY}\n")
        fake_runner.failures.add("update-initramfs")
        with pytest.raises(LimError, match="restored the backup") as excinfo:
            boot_update.update_image(_options(authorized_keys=(new_key,)), session, backend)
        assert _sha(keys) == original
        backup_dir = home / backup.BACKUPS_SUBPATH / "pi"
        (stamp,) = backup_dir.iterdir()
        assert str(stamp) in str(excinfo.value)
        assert stamp.stat().st_mode & 0o777 == 0o700
        assert (stamp / "boot/initramfs8").read_bytes() == b"old initramfs"

    @pytest.mark.usefixtures("home")
    def test_failed_rebuild_removes_files_the_update_added(self, tmp_path, fake_runner):
        backend = InitramfsToolsBackend()
        session = _image(tmp_path, backend)
        added = [target for _, target, _ in backend.tor_files(session.root_mount_path)]
        for target in added:
            target.unlink()
        fake_runner.failures.add("update-initramfs")
        with pytest.raises(LimError, match="restored the backup"):
            boot_update.update_image(_options(add_tor_unlock=True), session, backend)
        assert [target for target in added if target.exists()] == []

    @pytest.mark.usefixtures("home", "fake_runner")
    def test_os_error_during_update_restores_the_backup(self, tmp_path, monkeypatch):
        backend = InitramfsToolsBackend()
        session = _image(tmp_path, backend)
        keys = backend.authorized_keys_path(session.root_mount_path)
        original = _sha(keys)
        new_key = tmp_path / "new.pub"
        new_key.write_text(f"{NEW_KEY}\n")

        def broken(_root):
            raise OSError("disk full")

        monkeypatch.setattr(backend, "rebuild_initramfs", broken)
        with pytest.raises(LimError, match="restored the backup"):
            boot_update.update_image(_options(authorized_keys=(new_key,)), session, backend)
        assert _sha(keys) == original

    @pytest.mark.usefixtures("home")
    def test_failed_rebuild_restores_a_tree_with_symlinks(self, tmp_path, fake_runner):
        backend = InitramfsToolsBackend()
        session = _image(tmp_path, backend)
        link = session.root_mount_path / "etc/ssh/moduli.link"
        link.symlink_to("moduli")
        fake_runner.failures.add("update-initramfs")
        with pytest.raises(LimError, match="restored the backup"):
            boot_update.update_image(_options(), session, backend)
        assert os.readlink(link) == "moduli"

    @pytest.mark.usefixtures("home", "fake_runner")
    def test_failed_update_restores_a_symlink_it_replaced(self, tmp_path, monkeypatch):
        backend = InitramfsToolsBackend()
        session = _image(tmp_path, backend)
        link = session.root_mount_path / "etc/ssh/moduli.link"
        link.symlink_to("moduli")

        def replace_then_fail(_root):
            link.unlink()
            link.write_text("regular file\n")
            raise OSError("rebuild failed")

        monkeypatch.setattr(backend, "rebuild_initramfs", replace_then_fail)
        with pytest.raises(LimError, match="restored the backup"):
            boot_update.update_image(_options(), session, backend)
        assert os.readlink(link) == "moduli"

    @pytest.mark.usefixtures("fake_runner")
    def test_underscore_hostname_names_the_backup(self, tmp_path, home):
        backend = InitramfsToolsBackend()
        session = _image(tmp_path, backend)
        (session.root_mount_path / "etc/hostname").write_text("my_host\n")
        boot_update.update_image(_options(), session, backend)
        assert (home / backup.BACKUPS_SUBPATH / "my_host").is_dir()

    @pytest.mark.usefixtures("fake_runner")
    def test_path_like_hostname_is_refused_before_any_backup(self, tmp_path, home):
        backend = InitramfsToolsBackend()
        session = _image(tmp_path, backend)
        (session.root_mount_path / "etc/hostname").write_text("../x\n")
        with pytest.raises(LimError, match="no valid hostname"):
            boot_update.update_image(_options(), session, backend)
        assert not (home / backup.BACKUPS_SUBPATH).exists()

    @pytest.mark.usefixtures("fake_runner")
    def test_rotate_onion_rewrites_the_record(self, tmp_path, home, monkeypatch):
        backend = InitramfsToolsBackend()
        session = _image(tmp_path, backend)
        unlock.save_record(
            home, os.getuid(), os.getgid(), "pi", {"target": "keep.onion", "key": "/k"}
        )
        _new_onion(monkeypatch, "fresh.onion")
        boot_update.update_image(_options(rotate_onion=True), session, backend)
        record = json.loads((unlock.records_dir(home) / "pi.json").read_text())
        assert record["target"] == "fresh.onion"
        assert record["key"] == "/k"
        assert record["unlock_command"] == "cryptroot-unlock"

    @pytest.mark.usefixtures("fake_runner")
    def test_rotate_onion_without_tor_is_refused(self, tmp_path, home):
        backend = InitramfsToolsBackend()
        session = _image(tmp_path, backend)
        for _, target, _ in backend.tor_files(session.root_mount_path):
            target.unlink()
        with pytest.raises(LimError, match="--add-tor-unlock"):
            boot_update.update_image(_options(rotate_onion=True), session, backend)
        assert not (home / backup.BACKUPS_SUBPATH).exists()

    @pytest.mark.usefixtures("fake_runner")
    def test_rotate_host_keys_repins_the_new_keys(self, tmp_path, home, monkeypatch):
        backend = MkinitcpioBackend()
        session = _image(tmp_path, InitramfsToolsBackend())
        root = session.root_mount_path
        (root / "etc/mkinitcpio.conf").write_text("HOOKS=(base netconf tor dropbear encryptssh)\n")
        for source, target, _ in backend.tor_files(root):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())
        (root / "etc/ssh/ssh_host_ecdsa_key.pub").write_text("ecdsa-sha2-nistp256 AAAAold\n")
        _new_onion(monkeypatch, "unused.onion")

        def regenerate(*_args, **_kwargs):
            (root / "etc/ssh/ssh_host_ecdsa_key.pub").write_text(f"{HOST_KEY}\n")

        monkeypatch.setattr("lim.image.session.chroot_run", regenerate)
        boot_update.update_image(_options(rotate_host_keys=True), session, backend)
        pinned = (home / hostkeys.KNOWN_HOSTS_SUBPATH).read_text()
        assert pinned == f"{hostkeys.host_key_alias('pi')} {HOST_KEY}\n"


def _tree_digest(path):
    return {str(entry): _sha(entry) for entry in sorted(path.rglob("*")) if entry.is_file()}


def _plugged_device(monkeypatch, mount_folders):
    monkeypatch.setattr(system, "is_root", lambda: True)
    monkeypatch.setattr(device_module, "select_unmounted_device", lambda: Device("sda"))
    monkeypatch.setattr(boot_update.ImageSession, "make_working_folder", lambda _self: None)
    monkeypatch.setattr(boot_update.ImageSession, "make_mount_folders", mount_folders)


class TestRunBootUpdate:
    def test_replace_without_keys_is_refused_before_any_device(self, monkeypatch):
        monkeypatch.setattr(device_module, "select_unmounted_device", lambda: pytest.fail("device"))
        with pytest.raises(LimError, match="needs at least one"):
            boot_update.run_boot_update(_options(replace_authorized_keys=True))

    def test_non_luks_root_is_refused_before_decrypting(self, monkeypatch, fake_runner):
        _plugged_device(monkeypatch, lambda _self: None)
        fake_runner.outputs["TYPE"] = "ext4"
        with pytest.raises(LimError, match="not a lim-encrypted image"):
            boot_update.run_boot_update(_options())
        assert fake_runner.find("cryptsetup") == []

    def test_check_reports_and_writes_nothing(self, monkeypatch, fake_runner, tmp_path):
        backend = InitramfsToolsBackend()
        image = _image(tmp_path, backend)
        (image.root_mount_path / "usr/bin").mkdir(parents=True)
        (image.root_mount_path / "usr/bin/env").write_bytes(
            b"\x7fELF" + bytes([2, 1]) + bytes(12) + (183).to_bytes(2, "little")
        )
        backend.tor_files(image.root_mount_path)[0][1].write_text("old hook\n")

        def mount_folders(session):
            session.root_mount_path = image.root_mount_path
            session.boot_mount_path = image.boot_mount_path

        architectures = []
        _plugged_device(monkeypatch, mount_folders)
        monkeypatch.setattr(crossarch, "ensure_ready", architectures.append)
        fake_runner.outputs["TYPE"] = "crypto_LUKS"
        before = _tree_digest(tmp_path)
        with pytest.raises(SystemExit) as excinfo:
            boot_update.run_boot_update(_options(check=True))
        assert excinfo.value.code == 1
        assert architectures == ["aarch64"]
        assert _tree_digest(tmp_path) == before
