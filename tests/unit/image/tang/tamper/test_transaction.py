import pytest

from lim.core.errors import LimError
from lim.image.security.tamper import records, transaction
from tests.unit.image.tang.tamper.conftest import sha


def _fail_transaction(system, fake_packages, firmware):
    fake_packages.add("raspi-firmware", {"start4.elf": firmware})
    transaction.pre(system.root, ["raspi-firmware"])
    system.write_boot("initramfs8", b"initramfs half written")
    system.write_boot("start4.elf", firmware)
    return system.record_names()


@pytest.mark.usefixtures("fake_packages")
class TestSuccessfulTransaction:
    def test_a_kernel_update_gives_a_new_baseline_and_no_report(self, system, watcher):
        transaction.pre(system.root, ["linux-image"])
        system.write_boot("kernel8.img", b"kernel v2")
        system.write_boot("initramfs8", b"initramfs v2")
        transaction.post(system.root)
        assert system.stored() == system.current()
        assert watcher == []
        assert system.record_names() == ()
        assert records.current_name(system.root) is None

    def test_a_tampered_file_is_reported_and_never_baselined(self, system, watcher):
        system.write_boot("kernel8.img", b"evil kernel")
        before = system.stored()
        transaction.pre(system.root, ["linux-image"])
        system.write_boot("initramfs8", b"initramfs v2")
        transaction.post(system.root)
        assert watcher == [("tamper", {"source": "pre-transaction", "paths": ["kernel8.img"]})]
        assert system.stored() == before
        assert system.record_names() == ()

    @pytest.mark.usefixtures("watcher")
    def test_the_record_names_each_installed_package(self, system):
        record = transaction.pre(system.root, ["linux-image", "raspi-firmware", ""])
        stored = records.load(system.root, records.current_name(system.root))
        assert stored == record
        assert [package.name for package in stored.packages] == ["linux-image", "raspi-firmware"]
        assert stored.packages[0].sha256 == sha(b"linux-image")

    @pytest.mark.usefixtures("watcher")
    def test_post_without_a_record_takes_over_nothing(self, system):
        before = system.stored()
        system.write_boot("kernel8.img", b"kernel v2")
        transaction.post(system.root)
        assert system.stored() == before

    @pytest.mark.usefixtures("watcher")
    def test_a_missing_hash_file_stops_the_check(self, system):
        system.hash_file.unlink()
        with pytest.raises(LimError, match=r"boot-files\.sha256"):
            transaction.pre(system.root, ["linux-image"])


class TestFailedTransaction:
    @pytest.mark.usefixtures("watcher")
    def test_post_after_a_failed_package_run_takes_over_nothing_and_keeps_the_record(
        self, system, fake_packages
    ):
        before = system.stored()
        transaction.pre(system.root, ["linux-image"])
        system.write_boot("initramfs8", b"initramfs half written")
        fake_packages.failed = True
        transaction.post(system.root)
        assert system.stored() == before
        assert len(system.record_names()) == 1

    @pytest.mark.usefixtures("watcher")
    def test_the_record_of_a_failed_transaction_survives_a_later_one(self, system, fake_packages):
        left = _fail_transaction(system, fake_packages, b"firmware v2")
        fake_packages.add("vim", {})
        transaction.pre(system.root, ["vim"])
        transaction.post(system.root)
        assert system.record_names() == left
        assert records.current_name(system.root) is None

    def test_a_partial_package_change_is_taken_over_and_logged_without_report(
        self, system, watcher, fake_packages, capsys
    ):
        _fail_transaction(system, fake_packages, b"firmware v2")
        fake_packages.add("vim", {})
        transaction.pre(system.root, ["vim"])
        assert "start4.elf" in system.stored()
        assert system.stored()["start4.elf"] == sha(b"firmware v2")
        assert [kind for kind, _ in watcher] == ["failed-update"]
        logged = capsys.readouterr().err.splitlines()
        assert [line for line in logged if "start4.elf" in line and "partial package" in line]

    def test_the_initramfs_is_a_failed_update_at_every_check(self, system, watcher, fake_packages):
        _fail_transaction(system, fake_packages, b"firmware v2")
        fake_packages.add("vim", {})
        for _ in range(2):
            transaction.pre(system.root, ["vim"])
            transaction.post(system.root)
        reports = [("failed-update", {"source": "pre-transaction", "paths": ["initramfs8"]})]
        assert watcher == reports * 2
        assert system.stored()["initramfs8"] == sha(b"initramfs v1")

    @pytest.mark.parametrize("path", ["cmdline.txt", "config.txt"])
    def test_the_boot_config_stays_a_tamper_report_even_when_a_package_ships_it(
        self, system, watcher, fake_packages, path
    ):
        fake_packages.add("raspi-firmware", {path: b"init=/bin/sh"})
        transaction.pre(system.root, ["raspi-firmware"])
        system.write_boot(path, b"init=/bin/sh")
        fake_packages.add("vim", {})
        transaction.pre(system.root, ["vim"])
        assert ("tamper", {"source": "pre-transaction", "paths": [path]}) in watcher

    def test_a_package_failing_its_check_explains_nothing(self, system, watcher, fake_packages):
        _fail_transaction(system, fake_packages, b"firmware v2")
        fake_packages.refused.add("raspi-firmware")
        fake_packages.add("vim", {})
        before = system.stored()
        transaction.pre(system.root, ["vim"])
        transaction.post(system.root)
        assert ("tamper", {"source": "pre-transaction", "paths": ["start4.elf"]}) in watcher
        assert system.stored() == before

    @pytest.mark.usefixtures("watcher")
    def test_a_later_success_takes_over_only_its_own_packages_files(self, system, fake_packages):
        left = _fail_transaction(system, fake_packages, b"firmware v2")
        shipped = {"kernel8.img": b"kernel v2", "cmdline.txt": b"init=/bin/sh"}
        fake_packages.add("linux-image", shipped)
        before = system.stored()
        transaction.pre(system.root, ["linux-image"])
        for path, data in shipped.items():
            system.write_boot(path, data)
        system.write_boot("overlays/disable-bt.dtbo", b"dtbo v2")
        transaction.post(system.root)
        stored = system.stored()
        assert stored["kernel8.img"] == sha(b"kernel v2")
        assert stored["cmdline.txt"] == before["cmdline.txt"]
        assert stored["overlays/disable-bt.dtbo"] == sha(b"dtbo v1")
        assert stored["initramfs8"] == sha(b"initramfs v1")
        assert system.record_names() == left


class TestLostWatcher:
    def test_a_lost_report_without_tamper_warns_and_lets_the_transaction_run(
        self, system, fake_packages, lost_watcher, capsys
    ):
        left = _fail_transaction(system, fake_packages, b"firmware v2")
        fake_packages.add("vim", {})
        record = transaction.pre(system.root, ["vim"])
        assert record.takes_over
        assert len(system.record_names()) == len(left) + 1
        assert system.stored()["start4.elf"] == sha(b"firmware v2")
        assert lost_watcher in capsys.readouterr().err

    @pytest.mark.usefixtures("fake_packages")
    def test_a_lost_tamper_report_aborts_before_any_record(self, system, lost_watcher):
        system.write_boot("kernel8.img", b"evil kernel")
        before = system.stored()
        with pytest.raises(LimError, match=lost_watcher):
            transaction.pre(system.root, ["linux-image"])
        assert system.record_names() == ()
        assert system.stored() == before
