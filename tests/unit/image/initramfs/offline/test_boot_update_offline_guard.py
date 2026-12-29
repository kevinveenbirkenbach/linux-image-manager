import os
from pathlib import Path

import pytest

from lim.core.errors import LimError
from lim.image.initramfs.update import run as boot_update
from lim.image.security import unlock
from lim.image.security.tang import hashes
from lim.image.security.tang.options import NO_TANG
from tests.unit.image.initramfs._boot_update_image import (
    KEPT_ONION,
    digest,
    make_options,
    new_key_file,
)
from tests.unit.image.initramfs.offline import _plugged
from tests.unit.image.initramfs.remote._fakes import FULL_LISTING, ROOT_ENTRY
from tests.unit.image.tang.tamper.conftest import watch_image


@pytest.mark.usefixtures("home")
@pytest.mark.parametrize(
    ("dropped", "replacement"),
    [
        (ROOT_ENTRY, ""),
        (ROOT_ENTRY, ROOT_ENTRY.replace(" 66 ", "  0 ")),
        ("usr/sbin/dropbear\n", ""),
        ("usr/bin/tor\n", ""),
    ],
    ids=["missing crypttab", "empty crypttab", "missing dropbear", "missing tor"],
)
def test_missing_initramfs_entry_on_plugged_disk_restores_backup(
    tmp_path, fake_runner, monkeypatch, dropped, replacement
):
    backend, session, firmware, initrd = _plugged.raspios(tmp_path, monkeypatch)
    keys = backend.authorized_keys_path(session.root_mount_path)
    before_keys = digest(keys)
    fake_runner.outputs["lsinitramfs"] = FULL_LISTING.replace(dropped, replacement)
    options = make_options(authorized_keys=(new_key_file(tmp_path),))
    with pytest.raises(LimError, match="restored the backup"):
        boot_update.update_image(options, session, backend, NO_TANG)
    assert digest(keys) == before_keys
    assert (firmware / "initramfs8").read_bytes() == b"old initramfs"
    assert initrd.read_bytes() == b"old initrd"


@pytest.mark.usefixtures("home")
def test_complete_initramfs_on_plugged_disk_is_kept(tmp_path, fake_runner, monkeypatch):
    backend, session, firmware, initrd = _plugged.raspios(tmp_path, monkeypatch)
    fake_runner.outputs["lsinitramfs"] = FULL_LISTING
    boot_update.update_image(make_options(), session, backend, NO_TANG)
    listed = [command[-1] for command in fake_runner.find("lsinitramfs")]
    assert listed == ["/boot/firmware/initramfs8", "/boot/initrd.img-6.6-v8"]
    assert (firmware / "initramfs8").read_bytes() == b"new initramfs"
    assert initrd.read_bytes() == b"new initramfs"


def _watched_raspios(tmp_path, home, monkeypatch):
    backend, session, firmware, initrd = _plugged.raspios(tmp_path, monkeypatch)
    unlock.save_record(home, os.getuid(), os.getgid(), "pi", {"target": KEPT_ONION, "key": "/k"})
    store = watch_image(session.root_mount_path, Path("/boot/firmware"))
    hashes.write(store, hashes.hash_boot_dir(firmware))
    return backend, session, firmware, initrd


@pytest.mark.usefixtures("fake_runner")
def test_the_only_image_may_stay_as_it_was_when_it_is_accepted(tmp_path, home, monkeypatch, capsys):
    backend, session, firmware, initrd = _watched_raspios(tmp_path, home, monkeypatch)
    initrd.unlink()
    monkeypatch.setattr(backend, "rebuild_initramfs", lambda _root: None)
    options = make_options(accept_boot_files=(Path("/boot/firmware/initramfs8"),))
    boot_update.update_image(options, session, backend, NO_TANG)
    assert (firmware / "initramfs8").read_bytes() == b"old initramfs"
    assert "stays as it was" in capsys.readouterr().out


def test_an_accepted_image_with_new_content_and_the_old_time_is_checked(
    tmp_path, home, fake_runner, monkeypatch
):
    backend, session, firmware, initrd = _watched_raspios(tmp_path, home, monkeypatch)
    initrd.unlink()
    current = firmware / "initramfs8"
    changed_at = current.stat().st_mtime_ns

    def rebuild_within_the_same_tick(_root):
        current.write_bytes(b"new initramfs without dropbear")
        os.utime(current, ns=(changed_at, changed_at))

    monkeypatch.setattr(backend, "rebuild_initramfs", rebuild_within_the_same_tick)
    fake_runner.outputs["lsinitramfs"] = FULL_LISTING.replace("usr/sbin/dropbear\n", "")
    options = make_options(accept_boot_files=(Path("/boot/firmware/initramfs8"),))
    with pytest.raises(LimError, match="lacks dropbear"):
        boot_update.update_image(options, session, backend, NO_TANG)
    assert current.read_bytes() == b"old initramfs"


def test_accepted_untouched_image_is_skipped_when_rebuilt_image_passes(
    tmp_path, home, fake_runner, monkeypatch
):
    backend, session, firmware, _initrd = _watched_raspios(tmp_path, home, monkeypatch)
    stale = firmware / "initramfs_old"
    stale.write_bytes(b"kept by hand")
    os.utime(stale, ns=(1, 1))

    def rebuild_only_current(_root):
        current = firmware / "initramfs8"
        later = current.stat().st_mtime_ns + 1
        current.write_bytes(b"new initramfs")
        os.utime(current, ns=(later, later))
        initrd = session.root_mount_path / "boot/initrd.img-6.6-v8"
        os.utime(initrd, ns=(initrd.stat().st_mtime_ns + 1, initrd.stat().st_mtime_ns + 1))

    monkeypatch.setattr(backend, "rebuild_initramfs", rebuild_only_current)
    fake_runner.outputs["initramfs_old"] = ""
    fake_runner.outputs["lsinitramfs"] = FULL_LISTING
    options = make_options(accept_boot_files=(Path("/boot/firmware/initramfs_old"),))
    boot_update.update_image(options, session, backend, NO_TANG)
    listed = [command[-1] for command in fake_runner.find("lsinitramfs")]
    assert listed == ["/boot/firmware/initramfs8", "/boot/initrd.img-6.6-v8"]
