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
from lim.image.initramfs import mkinitcpio_hooks
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.initramfs.update import backup, files
from lim.image.plan import ImagePlan
from lim.image.security import boot_rights, encryption
from lim.storage import tables
from tests.unit.image.initramfs._boot_update_image import build_image, make_options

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


def test_a_killed_update_leaves_the_old_unlock_keys_whole(image, tmp_path):
    backend, session, _fstab = image
    root = session.root_mount_path
    keys = backend.authorized_keys_path(root)
    before = keys.read_bytes()
    added = tmp_path / "long.pub"
    added.write_text(f"ssh-ed25519 AAAAnew {'long ' * ROOM}\n")
    options = make_options(authorized_keys=(added,))
    assert _killed_when_a_file_reaches_the_room(
        lambda: files.write_authorized_keys(backend, root, options)
    )
    assert _half_written(keys.parent)
    assert keys.read_bytes() == before
    files.write_authorized_keys(backend, root, options)
    assert b"AAAAnew" in keys.read_bytes()
    assert keys.stat().st_mode & 0o777 == 0o600


def test_a_killed_change_leaves_the_old_boot_line_whole(image):
    backend, session, _fstab = image
    line = session.boot_mount_path / "cmdline.txt"
    text = f"root=/dev/mapper/x note={'long' * ROOM}"
    line.write_text(text)

    def add_the_clock():
        backend.enable_tor_boot(session.root_mount_path, session.boot_mount_path)

    assert _killed_when_a_file_reaches_the_room(add_the_clock)
    assert _half_written(line.parent)
    assert line.read_text() == text
    add_the_clock()
    assert " tor_ntp=" in line.read_text()


def _add_tor(root):
    mkinitcpio_hooks.insert_hook(root, "tor", ("dropbear",))


def _remove_dropbear(root):
    mkinitcpio_hooks.remove_hook(root, "dropbear")


@pytest.mark.parametrize(
    ("step", "hooks"),
    [(_add_tor, "base tor dropbear encryptssh"), (_remove_dropbear, "base encryptssh")],
)
def test_a_killed_change_of_the_hooks_leaves_the_old_config_whole(tmp_path, step, hooks):
    conf = tmp_path / mkinitcpio_hooks.MKINITCPIO_CONF_PATH
    conf.parent.mkdir()
    note = f"# {'made by hand ' * ROOM}\n"
    before = f"{note}HOOKS=(base dropbear encryptssh)\n"
    conf.write_text(before)
    assert _killed_when_a_file_reaches_the_room(lambda: step(tmp_path))
    assert _half_written(conf.parent)
    assert conf.read_text() == before
    step(tmp_path)
    assert conf.read_text() == f"{note}HOOKS=({hooks})\n"


@pytest.mark.usefixtures("fake_runner")
def test_a_byte_that_is_no_text_survives_the_setup_of_the_hooks(tmp_path):
    conf = tmp_path / mkinitcpio_hooks.MKINITCPIO_CONF_PATH
    conf.parent.mkdir()
    conf.write_bytes(b"# f\xfcr\nHOOKS=(base)\n")
    MkinitcpioBackend().configure_initramfs(ImagePlan(raspberry_pi_version="4"), tmp_path)
    kept, hooks, modules, binaries = conf.read_bytes().splitlines()
    assert (kept, b"dropbear" in hooks) == (b"# f\xfcr", True)
    assert (modules[:9], binaries[:10]) == (b"MODULES=(", b"BINARIES=(")


def test_a_byte_that_is_no_text_survives_a_change_of_the_boot_line(tmp_path):
    line = tmp_path / "cmdline.txt"
    line.write_bytes(b"root=/dev/mapper/x note=f\xfcr\n")
    InitramfsToolsBackend().enable_tor_boot(tmp_path, tmp_path)
    assert line.read_bytes().startswith(b"root=/dev/mapper/x note=f\xfcr tor_ntp=")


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
