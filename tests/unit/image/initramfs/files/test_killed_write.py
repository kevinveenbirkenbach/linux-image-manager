import contextlib
import errno
import io
import multiprocessing
import os
import resource
import signal
from pathlib import Path

import pytest

from lim.core.errors import LimError
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.update import backup
from lim.image.security import boot_rights, encryption
from lim.storage import tables
from tests.unit.image.initramfs.boot_update_image import build_image

ROOM = 4096
UNMAPPED_GROUP = Path("/proc/sys/kernel/overflowgid")
OPEN_FSTAB = "/dev/mapper/x / ext4 defaults 0 1\nUUID=B00T /boot/firmware vfat defaults 0 2\n"
LONG_FSTAB = f"{OPEN_FSTAB}# {'made by hand ' * ROOM}\n"


def _killed_when_a_file_reaches_the_room(step):
    def child():
        signal.signal(signal.SIGXFSZ, signal.SIG_DFL)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_FSIZE, (ROOM, ROOM))
        with contextlib.redirect_stdout(io.StringIO()):
            step()

    process = multiprocessing.get_context("fork").Process(target=child)
    process.start()
    process.join()
    return process.exitcode == -signal.SIGXFSZ


def _half_written(folder):
    return [path for path in folder.iterdir() if path.is_file() and path.stat().st_size == ROOM]


@pytest.fixture
def image(tmp_path):
    backend = InitramfsToolsBackend()
    session = build_image(tmp_path, backend)
    root = session.root_mount_path
    (root / "boot/firmware").mkdir()
    (root / "etc/initramfs-tools/initramfs.conf").write_text("MODULES=most\n")
    fstab = root / "etc/fstab"
    fstab.write_text(LONG_FSTAB)
    return backend, session, fstab


def _close(backend, session):
    boot_mount = Path(session.boot_bind_target())
    boot_rights.close(backend, session.root_mount_path, boot_mount)


def test_a_killed_update_leaves_the_old_fstab_whole_and_the_next_one_closes_it(image):
    backend, session, fstab = image
    assert _killed_when_a_file_reaches_the_room(lambda: _close(backend, session))
    assert _half_written(fstab.parent)
    assert fstab.read_text() == LONG_FSTAB
    _close(backend, session)
    assert fstab.read_text() != LONG_FSTAB
    assert fstab.read_text().endswith(LONG_FSTAB.removeprefix(OPEN_FSTAB))


def test_a_killed_encryption_leaves_the_old_fstab_whole(image):
    _backend, _session, fstab = image
    assert _killed_when_a_file_reaches_the_room(lambda: encryption.restrict_boot_mount(fstab))
    assert _half_written(fstab.parent)
    assert fstab.read_text() == LONG_FSTAB


def test_a_killed_rollback_leaves_the_fstab_of_the_update_whole(image, tmp_path):
    backend, session, fstab = image
    written = fstab.stat().st_mtime_ns
    saved = backup.create(tmp_path / "backups", session, ())
    _close(backend, session)
    closed = fstab.read_text()
    assert closed != LONG_FSTAB
    assert _killed_when_a_file_reaches_the_room(lambda: backup.restore(saved, session, ()))
    assert _half_written(fstab.parent)
    assert fstab.read_text() == closed
    backup.restore(saved, session, ())
    assert fstab.read_text() == LONG_FSTAB
    assert fstab.stat().st_mtime_ns == written


def test_a_rollback_on_a_full_disk_brings_every_file_back(image, tmp_path, monkeypatch):
    backend, session, fstab = image
    conf = session.root_mount_path / "etc/initramfs-tools/initramfs.conf"
    written = fstab.stat().st_mtime_ns

    def full_disk(*_args, **_kwargs):
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

    def step():
        _close(backend, session)
        assert fstab.read_text() != LONG_FSTAB
        monkeypatch.setattr(tables.tempfile, "mkstemp", full_disk)
        raise LimError("the rebuild filled the disk")

    prepared = backup.Prepared(backup.create(tmp_path / "backups", session, ()), (), [])
    with pytest.raises(LimError, match="filled the disk"):
        backup.with_rollback(prepared, session, step)
    assert (fstab.read_text(), conf.read_text()) == (LONG_FSTAB, "MODULES=most\n")
    assert fstab.stat().st_mtime_ns == written


def test_a_rollback_past_a_mounted_name_server_file_brings_every_file_back(
    image, tmp_path, monkeypatch
):
    _backend, session, _fstab = image
    root = session.root_mount_path
    resolver, torrc = root / backup.RESOLVER_PATH, root / "etc/tor/torrc"
    torrc.parent.mkdir(parents=True, exist_ok=True)
    resolver.write_text("nameserver 192.0.2.1\n")
    torrc.write_text("SocksPort 0\n")
    saved = backup.create(tmp_path / "backups", session, ())
    resolver.write_text("nameserver 192.0.2.2\n")
    torrc.write_text("SocksPort 9050\n")
    swap = Path.replace

    def refuse_the_mount(path, target):
        if Path(target) == resolver.resolve():
            raise OSError(errno.EBUSY, os.strerror(errno.EBUSY))
        return swap(path, target)

    monkeypatch.setattr(Path, "replace", refuse_the_mount)
    backup.restore(saved, session, ())
    assert resolver.read_text() == "nameserver 192.0.2.1\n"
    assert torrc.read_text() == "SocksPort 0\n"


def test_a_rollback_that_cannot_read_the_backup_leaves_the_fstab_whole(
    image, tmp_path, monkeypatch
):
    backend, session, fstab = image
    saved = backup.create(tmp_path / "backups", session, ())
    _close(backend, session)
    closed = fstab.read_text()

    def damaged(_path):
        raise OSError(errno.EIO, os.strerror(errno.EIO))

    monkeypatch.setattr(Path, "read_bytes", damaged)
    with pytest.raises(OSError, match=os.strerror(errno.EIO)):
        backup.restore(saved, session, ())
    assert fstab.read_text() == closed


def _foreign_owner():
    if os.geteuid() == 0:
        return 1234, 5678
    usable = {os.getgid(), *os.getgroups()} - {int(UNMAPPED_GROUP.read_text())}
    return os.getuid(), max(usable)


def test_a_replaced_fstab_keeps_its_owner_and_its_mode(image):
    backend, session, fstab = image
    owner, group = _foreign_owner()
    os.chown(fstab, owner, group)
    fstab.chmod(0o640)
    _close(backend, session)
    status = fstab.stat()
    assert fstab.read_text() != LONG_FSTAB
    assert (status.st_uid, status.st_gid, status.st_mode & 0o7777) == (owner, group, 0o640)
