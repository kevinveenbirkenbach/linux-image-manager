import os
import signal
from pathlib import Path

import pytest

from lim.core import system
from lim.core.errors import LimError
from lim.image.initramfs.update import run as boot_update
from lim.image.security import unlock
from lim.image.security.tamper import records, transaction
from lim.image.security.tang import boot_files, hashes
from lim.image.security.tang.options import NO_TANG
from lim.image.session import CHROOT_BINDS
from tests.unit.image.initramfs._boot_update_image import (
    WATCHED_BOOT_DIR,
    WatchedImage,
    ended_by,
    make_options,
    new_key_file,
    signal_before,
    stub_new_onion,
)
from tests.unit.image.tang.tamper.conftest import (
    leave_failed_transaction,
    sha,
    tamper_found,
)

pytestmark = pytest.mark.usefixtures("fake_runner")


@pytest.fixture
def image(tmp_path, home, monkeypatch):
    return WatchedImage(tmp_path, home, monkeypatch)


def _fail_transaction(image, monkeypatch):
    leave_failed_transaction(image.root, {"start4.elf": b"firmware v2"}, monkeypatch)
    (image.boot / "start4.elf").write_bytes(b"firmware v2")
    (image.boot / "initramfs8").write_bytes(b"initramfs half written")


def test_own_writes_are_taken_over(image):
    image.update()
    assert image.stored() == image.current()
    assert image.stored()["initramfs8"] == sha(b"initramfs rebuilt by lim")


@pytest.mark.usefixtures("quiet_signals")
@pytest.mark.parametrize(
    ("owner", "name"), [(boot_update.tang_flow.Change, "commit"), (boot_files, "take_over")]
)
def test_a_stop_signal_waits_until_the_hashes_of_a_finished_update_are_saved(
    image, monkeypatch, owner, name
):
    signal_before(monkeypatch, owner, name, signal.SIGTERM)
    with system.on_stop(system.interrupt):
        ended = ended_by(image.update)
    assert ended is None
    assert image.stored() == image.current()


def test_a_stop_while_the_resolver_is_borrowed_puts_the_own_one_back(image, monkeypatch):
    resolver = image.root / "etc/resolv.conf"
    resolver.write_text("nameserver 192.168.7.1\n")

    def borrow():
        resolver.write_text("nameserver 10.0.0.1\n")
        raise KeyboardInterrupt

    monkeypatch.setattr(image.session, "copy_resolv_conf", borrow)
    assert ended_by(image.update) is KeyboardInterrupt
    assert resolver.read_text() == "nameserver 192.168.7.1\n"


def test_a_chroot_install_sees_the_accepted_hashes_already_written(image, monkeypatch):
    (image.boot / "config.txt").write_bytes(b"dtoverlay=1\n")
    reports = []

    def install(_family, root, _packages):
        reports.append(tamper_found(root, hashes.read(image.hash_file), image.current()))

    monkeypatch.setattr(image.backend, "install_tor_packages", install)
    image.update("config.txt")
    assert reports == [()]


def test_a_failed_run_restores_the_hash_record_written_before_the_installs(image, monkeypatch):
    before = image.stored()
    (image.boot / "config.txt").write_bytes(b"dtoverlay=1\n")

    def broken(_root):
        raise LimError("rebuild broke")

    monkeypatch.setattr(image.backend, "rebuild_initramfs", broken)
    with pytest.raises(LimError, match="restored the backup"):
        image.update("config.txt")
    assert image.stored() == before


def test_an_unexplained_mismatch_stops_the_refresh_before_any_write(image):
    (image.boot / "kernel8.img").write_bytes(b"evil kernel")
    before = image.stored()
    with pytest.raises(LimError, match=r"Tamper report: the boot files kernel8\.img differ"):
        image.update()
    assert image.stored() == before
    assert not image.backed_up()
    assert (image.boot / "initramfs8").read_bytes() == b"old initramfs"


def test_two_accepted_files_are_taken_over_and_recorded(image, capsys):
    old = image.stored()
    edits = {"cmdline.txt": b"root=/dev/mapper/x quiet\n", "config.txt": b"dtoverlay=1\n"}
    for path, data in edits.items():
        (image.boot / path).write_bytes(data)
    image.update(*edits)
    accepted = [{"path": path, "old": old[path], "new": sha(edits[path])} for path in edits]
    assert image.record()["accepted_boot_files"] == accepted
    assert image.stored() == image.current()
    printed = capsys.readouterr().out
    assert all(entry["old"] in printed and entry["new"] in printed for entry in accepted)


def test_an_accepted_file_leaves_the_other_mismatches_a_tamper_report(image):
    (image.boot / "config.txt").write_bytes(b"dtoverlay=disable-bt\n")
    (image.boot / "kernel8.img").write_bytes(b"evil kernel")
    before = image.stored()
    with pytest.raises(LimError, match=r"boot files kernel8\.img differ"):
        image.update("config.txt")
    assert image.stored() == before
    assert not image.backed_up()


def test_a_link_on_the_boot_partition_is_never_accepted(image):
    (image.boot / "linked").symlink_to("kernel8.img")
    with pytest.raises(LimError, match="Refusing to accept linked "):
        image.update("linked")
    assert not image.backed_up()


@pytest.mark.parametrize("named", ["/etc/shadow", "/boot/firmware/../../etc/shadow", "config.txt"])
def test_a_path_outside_the_boot_partition_is_refused_before_any_write(image, named):
    options = make_options(accept_boot_files=(Path(named),))
    with pytest.raises(LimError, match=f"--accept-boot-file {named} lies outside"):
        boot_update.update_image(options, image.session, image.backend, NO_TANG)
    assert not image.backed_up()


def test_accepting_without_a_known_unlock_target_is_refused_before_any_write(image):
    for _, target, _ in image.backend.tor_files(image.root):
        target.unlink()
    unlock.save_record(image.home, os.getuid(), os.getgid(), "pi", {"key": "/k"})
    (image.boot / "config.txt").write_bytes(b"dtoverlay=1\n")
    stored, boot = image.stored(), image.current()
    with pytest.raises(LimError, match=r"no unlock target is known .*--unlock-target NAME"):
        image.update("config.txt")
    assert (image.stored(), image.current()) == (stored, boot)
    assert image.record() == {"key": "/k"}
    assert not image.backed_up()


def test_accepting_without_stored_hashes_is_refused_before_any_write(image):
    image.hash_file.unlink()
    with pytest.raises(LimError, match=r"needs stored boot file hashes"):
        image.update("config.txt")
    assert not image.backed_up()


def test_explained_pending_records_are_deleted_after_the_takeover(image, monkeypatch, capsys):
    _fail_transaction(image, monkeypatch)
    image.update()
    assert "start4.elf equals the file of a verified package" in capsys.readouterr().out
    assert (records.names(image.root), records.current_name(image.root)) == ((), None)
    assert image.stored() == image.current()
    assert image.stored()["start4.elf"] == sha(b"firmware v2")


def test_the_chroot_binds_are_mounted_before_the_adapter_reads_the_image(
    image, fake_runner, monkeypatch
):
    _fail_transaction(image, monkeypatch)
    adapter = transaction.ADAPTERS["apt"]
    real_verifier = adapter.verifier
    mounted = []

    def verifier(root):
        mounted.append({argv[-1] for argv in fake_runner.find("mount", "--bind")})
        return real_verifier(root)

    monkeypatch.setattr(adapter, "verifier", verifier)
    image.update()
    binds = {f"{image.root}/{name}" for name in CHROOT_BINDS}
    assert len(mounted) == 1
    assert binds <= mounted[0]


def test_an_initrd_the_rebuild_leaves_alone_rolls_the_boot_side_back(image, monkeypatch):
    _fail_transaction(image, monkeypatch)
    (image.boot / "initrd.img-stale").write_bytes(b"initrd the rebuild never writes")
    before, boot, left = image.stored(), image.current(), records.names(image.root)
    with pytest.raises(LimError):
        image.update()
    assert image.stored() == before
    assert image.current() == boot
    assert records.names(image.root) == left


def test_a_left_initramfs_the_rebuild_rewrites_byte_for_byte_is_taken_over(image, monkeypatch):
    _fail_transaction(image, monkeypatch)
    left = image.boot / "initramfs8"
    left.write_bytes(b"initramfs rebuilt by lim")
    os.utime(left, ns=(1, 1))
    image.update()
    assert image.stored() == image.current()
    assert records.names(image.root) == ()


@pytest.mark.parametrize("named", ["initrd.img-stale", "initramfs\u200b", r"start\u200b.elf"])
def test_an_accepted_file_that_no_rebuild_writes_is_taken_over(image, monkeypatch, named):
    _fail_transaction(image, monkeypatch)
    (image.boot / named.replace(r"\u200b", "\u200b")).write_bytes(b"the operator keeps it")
    image.update(named)
    assert image.stored() == image.current()
    assert records.names(image.root) == ()


@pytest.mark.parametrize(
    "flag", ["rotate_onion", "rotate_host_keys", "add_tor_unlock", "authorized_keys"]
)
def test_an_accepted_initramfs_left_alone_undoes_a_run_that_changes_the_unlock(
    image, monkeypatch, tmp_path, flag
):
    stub_new_onion(monkeypatch, "fresh.onion")
    monkeypatch.setattr(image.backend, "rebuild_initramfs", lambda _root: None)
    value = (new_key_file(tmp_path),) if flag == "authorized_keys" else True
    options = make_options(accept_boot_files=(WATCHED_BOOT_DIR / "initramfs8",), **{flag: value})
    before = image.stored(), image.current(), image.record()
    with pytest.raises(LimError, match=r"untouched.*restored the backup"):
        boot_update.update_image(options, image.session, image.backend, NO_TANG)
    assert (image.stored(), image.current(), image.record()) == before


def test_a_stopped_refresh_keeps_the_pending_records(image, monkeypatch):
    _fail_transaction(image, monkeypatch)
    (image.boot / "cmdline.txt").write_bytes(b"init=/bin/sh\n")
    left = records.names(image.root)
    with pytest.raises(LimError, match=r"boot files cmdline\.txt differ"):
        image.update()
    assert records.names(image.root) == left
