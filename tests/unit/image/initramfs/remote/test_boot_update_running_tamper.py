from pathlib import Path

import pytest

from lim.core.errors import LimError
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.update import run, running
from lim.image.security.tamper import records, transaction
from lim.image.security.tang import hashes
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


def test_no_package_transaction_can_start_while_the_update_rebuilds(watched, monkeypatch):
    lock = watched.root / "var/lib/dpkg/lock-frontend"
    lock.parent.mkdir(parents=True)
    rebuild = InitramfsToolsBackend.rebuild_initramfs
    free = []

    def rebuild_and_probe(self, root):
        free.append(could_lock(lock))
        rebuild(self, root)

    monkeypatch.setattr(InitramfsToolsBackend, "rebuild_initramfs", rebuild_and_probe)
    watched.update()
    assert free == [False]
    assert could_lock(lock)


def test_a_transaction_that_starts_during_the_update_keeps_its_record(watched, monkeypatch):
    leave_failed_transaction(watched.root, {}, monkeypatch)
    prepare = run.prepare

    def prepare_while_apt_starts(*args):
        transaction.ADAPTERS["apt"].locked = True
        return prepare(*args)

    monkeypatch.setattr(run, "prepare", prepare_while_apt_starts)
    before, running_now = watched.stored(), records.names(watched.root)
    with pytest.raises(LimError, match="package transaction"):
        watched.update()
    assert records.names(watched.root) == running_now
    assert records.current_name(watched.root) == running_now[0]
    assert watched.stored() == before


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
