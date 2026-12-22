import pytest

from lim.image.security.tamper import entry, transaction
from lim.image.security.tamper import settings as tamper_settings
from lim.image.security.tamper.watcher import SENDER, TRANSPORT_DIGEST
from tests.unit.image.tang.tamper.conftest import sha

DIGEST = sha(b"transport config")


@pytest.fixture
def digest_file(system):
    path = tamper_settings.under(system.root, TRANSPORT_DIGEST)
    path.parent.mkdir(parents=True)
    path.write_text(DIGEST + "\n")
    return path


def _boot_payload(**extra):
    return {"source": "boot", "transport_config_sha256": DIGEST, **extra}


def _leave_failed_transaction(system, fake_packages):
    fake_packages.add("raspi-firmware", {"start4.elf": b"firmware v2"})
    transaction.pre(system.root, ["raspi-firmware"])
    system.write_boot("start4.elf", b"firmware v2")


@pytest.mark.usefixtures("fake_packages", "digest_file")
class TestBootCheck:
    def test_unchanged_boot_files_confirm_with_the_transport_digest(self, system, watcher):
        transaction.boot(system.root)
        assert watcher == [("confirm", _boot_payload())]

    def test_a_changed_boot_file_is_a_tamper_report_without_confirm(self, system, watcher):
        system.write_boot("kernel8.img", b"evil kernel")
        before = system.stored()
        transaction.boot(system.root)
        assert watcher == [("tamper", _boot_payload(paths=["kernel8.img"]))]
        assert system.stored() == before

    def test_an_initramfs_after_a_failed_transaction_is_a_failed_update(
        self, system, watcher, fake_packages
    ):
        _leave_failed_transaction(system, fake_packages)
        system.write_boot("initramfs8", b"initramfs half written")
        transaction.boot(system.root)
        assert watcher == [("failed-update", _boot_payload(paths=["initramfs8"]))]

    def test_a_partial_package_change_is_taken_over_and_confirmed(
        self, system, watcher, fake_packages
    ):
        _leave_failed_transaction(system, fake_packages)
        transaction.boot(system.root)
        assert system.stored()["start4.elf"] == sha(b"firmware v2")
        assert watcher == [("confirm", _boot_payload())]


@pytest.fixture
def entry_root(system, monkeypatch):
    monkeypatch.setattr(entry, "ROOT", system.root)


@pytest.mark.usefixtures("fake_packages", "entry_root")
class TestBootCheckFailsLoudly:
    @pytest.mark.usefixtures("digest_file")
    def test_a_missing_sender_fails_the_unit_and_names_it(self, system, capsys):
        assert not tamper_settings.under(system.root, SENDER).exists()
        assert entry.main(["boot"]) == 1
        assert str(SENDER) in capsys.readouterr().err

    def test_a_missing_digest_still_confirms_with_null_then_fails(self, system, watcher, capsys):
        assert entry.main(["boot"]) == 1
        assert watcher == [("confirm", {"source": "boot", "transport_config_sha256": None})]
        digest_path = tamper_settings.under(system.root, TRANSPORT_DIGEST)
        assert str(digest_path) in capsys.readouterr().err

    def test_a_malformed_digest_still_reports_tamper_with_null_then_fails(
        self, system, watcher, digest_file, capsys
    ):
        digest_file.write_text("not a digest\n")
        system.write_boot("kernel8.img", b"evil kernel")
        assert entry.main(["boot"]) == 1
        payload = {"source": "boot", "transport_config_sha256": None, "paths": ["kernel8.img"]}
        assert watcher == [("tamper", payload)]
        assert str(digest_file) in capsys.readouterr().err
