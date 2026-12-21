import json
import os
from pathlib import Path

import pytest

from lim.core.errors import LimError
from lim.image.initramfs.update import backup
from lim.image.initramfs.update import run as boot_update
from lim.image.security import unlock
from lim.image.security.tamper import records, transaction
from lim.image.security.tamper import settings as tamper_settings
from lim.image.security.tamper.records import Package
from lim.image.security.tang import hashes
from lim.image.security.tang.options import NO_TANG
from lim.image.session import CHROOT_BINDS
from tests.unit.image.initramfs.boot_update_image import make_options, recorded_image
from tests.unit.image.tang.tamper.conftest import FakePackages, sha

BOOT_DIR = Path("/boot/firmware")


class Image:
    def __init__(self, tmp_path, home):
        self.backend, self.session = recorded_image(tmp_path, home, "/k")
        self.home = home
        self.root = self.session.root_mount_path
        self.boot = self.session.boot_mount_path
        self.hash_file = tamper_settings.under(self.root, hashes.HASH_FILE)
        settings = tamper_settings.under(self.root, tamper_settings.SETTINGS_FILE)
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text(tamper_settings.render(tamper_settings.Settings(BOOT_DIR, "apt")))
        (self.boot / "config.txt").write_bytes(b"auto_initramfs=1\n")
        (self.boot / "kernel8.img").write_bytes(b"kernel v1")
        hashes.write(self.hash_file, hashes.hash_boot_dir(self.boot))

    def stored(self):
        return hashes.read(self.hash_file)

    def current(self):
        return hashes.hash_boot_dir(self.boot)

    def update(self, *accepted):
        options = make_options(accept_boot_files=tuple(BOOT_DIR / name for name in accepted))
        boot_update.update_image(options, self.session, self.backend, NO_TANG)

    def backed_up(self):
        return (self.home / backup.BACKUPS_SUBPATH).exists()

    def record(self):
        return json.loads((unlock.records_dir(self.home) / "pi.json").read_text())


@pytest.fixture
def image(tmp_path, home, fake_runner, monkeypatch):
    built = Image(tmp_path, home)

    def rebuild(_root):
        (built.boot / "initramfs8").write_bytes(b"initramfs rebuilt by lim")

    monkeypatch.setattr(built.backend, "rebuild_initramfs", rebuild)
    return built


def _fail_transaction(image, monkeypatch):
    fake = FakePackages()
    fake.add("raspi-firmware", {"start4.elf": b"firmware v2"})
    monkeypatch.setitem(transaction.ADAPTERS, "apt", fake)
    package = Package("raspi-firmware", "1.0", "/var/cache/raspi-firmware.deb", sha(b"x"))
    records.create(image.root, (package,), takes_over=True)
    (image.boot / "start4.elf").write_bytes(b"firmware v2")
    (image.boot / "initramfs8").write_bytes(b"initramfs half written")


def test_own_writes_are_taken_over(image):
    image.update()
    assert image.stored() == image.current()
    assert image.stored()["initramfs8"] == sha(b"initramfs rebuilt by lim")


def test_a_chroot_install_sees_the_accepted_hashes_already_written(image, monkeypatch):
    (image.boot / "config.txt").write_bytes(b"dtoverlay=1\n")
    reports = []

    def install(_family, root, _packages):
        stored = hashes.read(image.hash_file)
        state = transaction.State(root, tamper_settings.load(root), stored, image.current())
        reports.append(transaction.check(state, records.every(root)).tamper)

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


def test_explained_pending_records_are_deleted_after_the_takeover(image, monkeypatch):
    _fail_transaction(image, monkeypatch)
    image.update()
    assert records.names(image.root) == ()
    assert records.current_name(image.root) is None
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


def test_an_initrd_the_rebuild_leaves_alone_is_never_taken_over(image, monkeypatch):
    _fail_transaction(image, monkeypatch)
    (image.boot / "initrd.img-stale").write_bytes(b"initrd the rebuild never writes")
    before, left = image.stored(), records.names(image.root)
    with pytest.raises(LimError, match=r"initrd\.img-stale"):
        image.update()
    assert image.stored() == before
    assert records.names(image.root) == left


def test_an_accepted_stale_initrd_is_taken_over(image, monkeypatch):
    _fail_transaction(image, monkeypatch)
    (image.boot / "initrd.img-stale").write_bytes(b"initrd the operator keeps")
    image.update("initrd.img-stale")
    assert image.stored() == image.current()
    assert records.names(image.root) == ()


def test_a_stopped_refresh_keeps_the_pending_records(image, monkeypatch):
    _fail_transaction(image, monkeypatch)
    (image.boot / "cmdline.txt").write_bytes(b"init=/bin/sh\n")
    left = records.names(image.root)
    with pytest.raises(LimError, match=r"boot files cmdline\.txt differ"):
        image.update()
    assert records.names(image.root) == left
