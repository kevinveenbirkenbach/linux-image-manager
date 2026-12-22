import json
import os

import pytest

from lim.core.errors import LimError
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.update import backup
from lim.image.initramfs.update import run as boot_update
from lim.image.security import unlock
from lim.image.security.tang.options import NO_TANG
from tests.unit.image.initramfs.boot_update_image import (
    DISK_UUID,
    build_image,
    make_options,
    stub_new_onion,
)


def _save_records(home, luks_uuid, *names):
    for name in names:
        record = {"target": f"{name}.onion", "key": "/k", "luks_uuid": luks_uuid}
        unlock.save_record(home, os.getuid(), os.getgid(), name, record)


def _contents(folder):
    return {entry.name: entry.read_text() for entry in sorted(folder.iterdir())}


@pytest.mark.usefixtures("fake_runner")
class TestUnlockRecordSelection:
    def test_several_records_of_the_disk_are_refused_listing_them(self, tmp_path, home):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        _save_records(home, DISK_UUID, "pi", "pi-old")
        before = _contents(unlock.records_dir(home))
        with pytest.raises(LimError, match=r"Candidate records: \['pi', 'pi-old'\]\."):
            boot_update.update_image(make_options(rotate_onion=True), session, backend, NO_TANG)
        assert not (home / backup.BACKUPS_SUBPATH).exists()
        assert _contents(unlock.records_dir(home)) == before

    def test_unlock_target_picks_one_of_several_records(self, tmp_path, home, monkeypatch):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        _save_records(home, DISK_UUID, "pi", "pi-old")
        stub_new_onion(monkeypatch, "fresh.onion")
        options = make_options(rotate_onion=True, unlock_target="pi-old")
        boot_update.update_image(options, session, backend, NO_TANG)
        records = unlock.records_dir(home)
        assert json.loads((records / "pi-old.json").read_text())["target"] == "fresh.onion"
        assert json.loads((records / "pi.json").read_text())["target"] == "pi.onion"

    def test_unknown_unlock_target_is_refused_before_any_backup(self, tmp_path, home):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        _save_records(home, DISK_UUID, "pi")
        options = make_options(rotate_onion=True, unlock_target="nope")
        with pytest.raises(LimError, match="No unlock record is named nope"):
            boot_update.update_image(options, session, backend, NO_TANG)
        assert not (home / backup.BACKUPS_SUBPATH).exists()

    def test_unlock_target_of_another_disk_is_refused(self, tmp_path, home):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        _save_records(home, "disk-b", "other")
        options = make_options(rotate_onion=True, unlock_target="other")
        with pytest.raises(LimError, match="LUKS UUID disk-b"):
            boot_update.update_image(options, session, backend, NO_TANG)
        assert not (home / backup.BACKUPS_SUBPATH).exists()

    def test_record_bound_to_the_disk_is_found_under_another_name(
        self, tmp_path, home, monkeypatch
    ):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        _save_records(home, DISK_UUID, "renamed")
        stub_new_onion(monkeypatch, "fresh.onion")
        boot_update.update_image(make_options(rotate_onion=True), session, backend, NO_TANG)
        records = unlock.records_dir(home)
        assert json.loads((records / "renamed.json").read_text())["target"] == "fresh.onion"
        assert not (records / "pi.json").exists()

    @pytest.mark.parametrize(("luks_uuid", "other"), [("", "legacy"), ("disk-b", "other")])
    def test_onion_rotation_does_not_create_a_record_beside_another(
        self, tmp_path, home, luks_uuid, other
    ):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        _save_records(home, luks_uuid, other)
        with pytest.raises(LimError, match=rf"Candidate records: \['{other}'\]\."):
            boot_update.update_image(make_options(rotate_onion=True), session, backend, NO_TANG)
        assert not (home / backup.BACKUPS_SUBPATH).exists()
        assert sorted(unlock.records_dir(home).iterdir()) == [
            unlock.records_dir(home) / f"{other}.json"
        ]

    def test_unreadable_record_keeps_the_store_from_counting_as_empty(self, tmp_path, home):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        records = unlock.records_dir(home)
        records.mkdir(parents=True)
        (records / "legacy.json").write_text("{not json")
        with pytest.raises(LimError, match=r"unreadable records: \['legacy'\]"):
            boot_update.update_image(make_options(rotate_onion=True), session, backend, NO_TANG)
        assert not (home / backup.BACKUPS_SUBPATH).exists()
        assert sorted(records.iterdir()) == [records / "legacy.json"]

    def test_record_taken_by_another_disk_meanwhile_is_not_overwritten(
        self, tmp_path, home, monkeypatch
    ):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        stub_new_onion(monkeypatch, "fresh.onion")
        select = boot_update.records.select

        def select_then_lose_the_race(*args):
            selected = select(*args)
            _save_records(home, "other-disk", selected[0])
            return selected

        monkeypatch.setattr(boot_update.records, "select", select_then_lose_the_race)
        with pytest.raises(LimError, match="Boot side updated, but saving"):
            boot_update.update_image(make_options(rotate_onion=True), session, backend, NO_TANG)
        saved = json.loads((unlock.records_dir(home) / "pi.json").read_text())
        assert saved["luks_uuid"] == "other-disk"

    def test_unbound_record_under_another_name_is_refused_listing_it(
        self, tmp_path, home, monkeypatch
    ):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        for _, target, _ in backend.tor_files(session.root_mount_path):
            target.unlink()
        _save_records(home, "", "legacy")
        monkeypatch.setattr(backend, "rotate_host_keys", lambda _root: pytest.fail("rotate"))
        with pytest.raises(LimError, match=r"Candidate records: \['legacy'\]\."):
            boot_update.update_image(make_options(rotate_host_keys=True), session, backend, NO_TANG)
        assert not (home / backup.BACKUPS_SUBPATH).exists()
