import json

import pytest

from lim.image.security.tamper import entry, transaction
from lim.image.security.tamper import settings as tamper_settings
from lim.image.security.tamper.watcher import SENDER, TRANSPORT_CONFIG, TRANSPORT_DIGEST
from lim.image.security.tang import hashes
from tests.unit.image.tang.tamper.conftest import break_reading, sha

DIGEST = sha(b"transport config")
WATCHER_LINE_LIMIT = 65536


@pytest.fixture
def digest_path(system):
    transport = tamper_settings.under(system.root, TRANSPORT_CONFIG)
    transport.parent.mkdir()
    transport.write_bytes(b"transport config")
    return tamper_settings.under(system.root, TRANSPORT_DIGEST)


@pytest.fixture
def digest_file(digest_path):
    digest_path.parent.mkdir(parents=True)
    digest_path.write_text(DIGEST + "\n")
    return digest_path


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

    def test_a_boot_that_still_used_a_removed_transport_names_it(self, system, watcher):
        tamper_settings.under(system.root, TRANSPORT_CONFIG).unlink()
        transaction.boot(system.root)
        assert watcher == [("confirm", _boot_payload())]

    def test_a_changed_boot_file_is_a_tamper_report_without_confirm(self, system, watcher):
        system.write_boot("kernel8.img", b"evil kernel")
        before = system.stored()
        transaction.boot(system.root)
        assert watcher == [("tamper", _boot_payload(paths=["kernel8.img"]))]
        assert system.stored() == before

    @pytest.mark.parametrize(
        ("name", "shown"), [("Icon\r", "Icon\\r"), ("a\nb", "a\\nb"), ("a\\b", "a\\\\b")]
    )
    def test_a_file_with_an_odd_name_never_hides_a_changed_kernel(
        self, system, watcher, name, shown
    ):
        system.write_boot("kernel8.img", b"evil kernel")
        system.write_boot(name, b"")
        transaction.boot(system.root)
        assert watcher == [("tamper", _boot_payload(paths=sorted([shown, "kernel8.img"])))]

    @pytest.mark.parametrize("broken", ["config.txt", "overlays"])
    def test_a_read_error_never_hides_a_changed_kernel(self, system, watcher, monkeypatch, broken):
        system.write_boot("kernel8.img", b"evil kernel")
        break_reading(monkeypatch, broken)
        transaction.boot(system.root)
        [(kind, payload)] = watcher
        assert kind == "tamper"
        assert {"kernel8.img", broken} <= set(payload["paths"])

    def test_longer_paths_than_lim_checks_are_a_tamper_report(self, system, watcher, monkeypatch):
        monkeypatch.setattr(hashes, "MAX_PATHS_LENGTH", 2 * len(str(system.boot / "config.txt")))
        transaction.boot(system.root)
        [(kind, payload)] = watcher
        assert kind == "tamper"
        assert "." in payload["paths"]

    def test_a_flood_of_files_still_fits_into_one_tamper_report(self, system, watcher):
        for number in range(400):
            system.write_boot(f"{number:03}{'x' * 200}", b"")
        transaction.boot(system.root)
        [(kind, payload)] = watcher
        assert kind == "tamper"
        assert len(json.dumps(payload)) < WATCHER_LINE_LIMIT
        assert payload["paths"][-1] == f"and {400 - len(payload['paths']) + 1} more"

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

    def test_a_server_without_a_transport_confirms_and_the_unit_succeeds(self, watcher):
        assert entry.main(["boot"]) == 0
        assert watcher == [("confirm", {"source": "boot"})]

    def test_a_missing_digest_still_confirms_with_null_then_fails(
        self, watcher, digest_path, capsys
    ):
        assert entry.main(["boot"]) == 1
        assert watcher == [("confirm", {"source": "boot", "transport_config_sha256": None})]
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
