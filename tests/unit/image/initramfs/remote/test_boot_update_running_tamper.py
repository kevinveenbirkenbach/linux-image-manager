from pathlib import Path

import pytest

from lim.core.errors import LimError
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.update import backup, running
from lim.image.security.tamper import records, transaction
from lim.image.security.tang import boot_files, hashes
from tests.unit.image.initramfs.boot_update_image import make_options
from tests.unit.image.initramfs.remote.fakes import (
    FULL_LISTING,
    rebuilds_images,
    renumber,
    running_root,
)
from tests.unit.image.tang.tamper.conftest import (
    could_lock,
    leave_failed_transaction,
    tamper_found,
    watch_image,
)

BOOT_DIR = Path("/boot/firmware")
ROTATE_BOTH = {"rotate_host_keys": True, "rotate_system_host_keys": True}


class Watched:
    def __init__(self, tmp_path):
        _backend, self.root = running_root(tmp_path)
        self.boot = self.root / "boot/firmware"
        self.backups = tmp_path / "backups"
        self.store = watch_image(self.root, BOOT_DIR)
        (self.boot / "kernel8.img").write_bytes(b"kernel v1")
        hashes.write(self.store, hashes.hash_boot_dir(self.boot))

    def stored(self):
        return hashes.read(self.store)

    def current(self):
        return hashes.hash_boot_dir(self.boot)

    def update(self, **flags):
        return running.update_running_system(make_options(**flags), self.root, self.backups)


@pytest.fixture
def watched(tmp_path, fake_runner, monkeypatch):
    rebuilds_images(monkeypatch)
    fake_runner.outputs["lsinitramfs"] = FULL_LISTING
    return Watched(tmp_path)


def test_the_rebuilt_boot_files_are_taken_over(watched):
    watched.update()
    assert watched.stored() == watched.current()
    assert tamper_found(watched.root, watched.stored(), watched.current()) == ()


def test_a_changed_boot_file_stops_the_update_before_any_write(watched):
    (watched.boot / "kernel8.img").write_bytes(b"evil kernel")
    before = watched.stored()
    with pytest.raises(LimError, match=r"Tamper report: the boot files kernel8\.img differ"):
        watched.update()
    assert watched.stored() == before
    assert not watched.backups.exists()
    assert (watched.boot / "initramfs8").read_bytes() == b"old initramfs"


def test_an_initrd_the_rebuild_leaves_alone_restores_the_backup(watched, monkeypatch):
    leave_failed_transaction(watched.root, {}, monkeypatch)
    (watched.boot / "initrd.img-stale").write_bytes(b"initrd the rebuild never writes")
    before, left = watched.stored(), records.names(watched.root)
    with pytest.raises(LimError, match="left by a failed package transaction"):
        watched.update()
    assert watched.stored() == before
    assert records.names(watched.root) == left
    assert (watched.boot / "initramfs8").read_bytes() == b"old initramfs"


def test_a_left_initrd_with_only_a_new_inode_number_stays_stale(watched, monkeypatch):
    leave_failed_transaction(watched.root, {}, monkeypatch)
    stale = watched.boot / "initrd.img-stale"
    stale.write_bytes(b"initrd the rebuild never writes")
    rebuild = InitramfsToolsBackend.rebuild_initramfs

    def rebuild_and_renumber(self, root):
        rebuild(self, root)
        renumber(stale)

    monkeypatch.setattr(InitramfsToolsBackend, "rebuild_initramfs", rebuild_and_renumber)
    with pytest.raises(LimError, match="left by a failed package transaction"):
        watched.update()


def test_a_tamper_report_names_the_offline_update_as_the_way_to_accept(watched):
    (watched.boot / "kernel8.img").write_bytes(b"kernel changed by hand")
    with pytest.raises(LimError, match="--accept-boot-file PATH in an offline boot-update"):
        watched.update()


def test_a_left_initrd_names_the_offline_update_as_the_way_to_accept(watched, monkeypatch):
    leave_failed_transaction(watched.root, {}, monkeypatch)
    (watched.boot / "initrd.img-stale").write_bytes(b"initrd the rebuild never writes")
    with pytest.raises(LimError, match="--accept-boot-file PATH in an offline boot-update"):
        watched.update()


class Probed:
    def __init__(self, watched, monkeypatch):
        self.lock = watched.root / "var/lib/dpkg/lock-frontend"
        self.lock.parent.mkdir(parents=True)
        self.free = {}
        self.monkeypatch = monkeypatch

    def at(self, owner, name):
        original = getattr(owner, name)

        def probe(*args):
            self.free[name] = could_lock(self.lock)
            return original(*args)

        self.monkeypatch.setattr(owner, name, probe)


def test_no_package_transaction_can_start_from_the_backup_to_the_takeover(watched, monkeypatch):
    probed = Probed(watched, monkeypatch)
    probed.at(backup, "create")
    probed.at(InitramfsToolsBackend, "rebuild_initramfs")
    probed.at(boot_files, "take_over")
    watched.update()
    assert probed.free == {"create": False, "rebuild_initramfs": False, "take_over": False}
    assert could_lock(probed.lock)


def test_no_package_transaction_can_start_before_a_failed_update_is_restored(watched, monkeypatch):
    probed = Probed(watched, monkeypatch)
    probed.at(backup, "restore")

    def broken(_self, _root):
        raise LimError("update-initramfs failed")

    monkeypatch.setattr(InitramfsToolsBackend, "rebuild_initramfs", broken)
    with pytest.raises(LimError, match="restored the backup"):
        watched.update()
    assert probed.free == {"restore": False}
    assert could_lock(probed.lock)


def test_lim_installs_missing_packages_while_the_lock_is_free(watched, monkeypatch):
    probed = Probed(watched, monkeypatch)
    missing = [["tor"], []]

    def install(_family, _root, names):
        if names:
            probed.free[" ".join(names)] = could_lock(probed.lock)

    monkeypatch.setattr(
        InitramfsToolsBackend, "missing_tor_packages", lambda *_args: missing.pop(0)
    )
    monkeypatch.setattr(InitramfsToolsBackend, "tor_files_installed", lambda *_args: False)
    monkeypatch.setattr(InitramfsToolsBackend, "install_tor_packages", staticmethod(install))
    watched.update(add_tor_unlock=True)
    assert probed.free == {"tor": True}
    assert watched.stored() == watched.current()


def test_a_running_package_transaction_stops_the_update_before_any_write(watched, monkeypatch):
    leave_failed_transaction(watched.root, {}, monkeypatch)
    transaction.ADAPTERS["apt"].locked = True
    running_now = records.names(watched.root)
    with pytest.raises(LimError, match="package transaction"):
        watched.update()
    assert records.names(watched.root) == running_now
    assert records.current_name(watched.root) == running_now[0]
    assert not watched.backups.exists()
    assert (watched.boot / "initramfs8").read_bytes() == b"old initramfs"


def test_a_rejected_sshd_config_restores_the_stored_hashes(watched, fake_runner):
    fake_runner.success_by_fragment["systemctl cat -- ssh.service"] = True
    fake_runner.failures.add("sshd -t")
    before = watched.stored()
    with pytest.raises(LimError, match="sshd -t rejects"):
        watched.update(**ROTATE_BOTH)
    assert watched.stored() == before
    assert watched.stored() == watched.current()
