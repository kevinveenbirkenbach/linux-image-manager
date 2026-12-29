import errno
import json
import os
import re
import shlex

import pytest

from lim import cli
from lim.core import statefile
from lim.core.errors import LimError
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.update import backup
from lim.image.initramfs.update import run as boot_update
from lim.image.initramfs.update.options import from_args
from lim.image.security import hostkeys, unlock
from lim.image.security.tang.options import NO_TANG
from tests.unit.image.initramfs._boot_update_image import (
    DISK_UUID,
    HOST_KEY,
    KEPT_ONION,
    build_image,
    make_options,
    new_key_file,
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

    def test_a_rebuild_that_wrote_no_initramfs_keeps_the_record(self, tmp_path, home, monkeypatch):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        _save_records(home, DISK_UUID, "pi")
        before = _contents(unlock.records_dir(home))
        stub_new_onion(monkeypatch, "fresh.onion")
        monkeypatch.setattr(backend, "rebuild_initramfs", lambda _root: None)
        with pytest.raises(LimError, match=r"untouched.*restored the backup"):
            boot_update.update_image(make_options(rotate_onion=True), session, backend, NO_TANG)
        assert _contents(unlock.records_dir(home)) == before

    def test_unknown_unlock_target_is_refused_before_any_backup(self, tmp_path, home):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        _save_records(home, DISK_UUID, "pi")
        options = make_options(rotate_onion=True, unlock_target="nope")
        with pytest.raises(LimError, match="No readable unlock record is named nope"):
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

    def test_onion_rotation_does_not_create_a_record_beside_another(self, tmp_path, home):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        _save_records(home, "disk-b", "other")
        with pytest.raises(LimError, match=r"belongs to this disk\. If the disk has none"):
            boot_update.update_image(make_options(rotate_onion=True), session, backend, NO_TANG)
        assert not (home / backup.BACKUPS_SUBPATH).exists()
        assert list(_contents(unlock.records_dir(home))) == ["other.json"]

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

    def test_a_record_whose_name_lim_never_gives_is_not_used(self, tmp_path, home):
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        records = unlock.records_dir(home)
        records.mkdir(parents=True)
        (records / "pi\x1b[2J.json").write_text(json.dumps({"luks_uuid": DISK_UUID}))
        with pytest.raises(LimError, match=r"unreadable records: \['pi\\x1b\[2J'\]"):
            boot_update.update_image(make_options(rotate_onion=True), session, backend, NO_TANG)
        assert not (home / backup.BACKUPS_SUBPATH).exists()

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


@pytest.fixture
def update(tmp_path, fake_runner):
    backend = InitramfsToolsBackend()
    session = build_image(tmp_path, backend)
    key_dir = backend.authorized_keys_path(session.root_mount_path).parent
    (key_dir / "dropbear_ed25519_host_key").touch()
    fake_runner.outputs["dropbearkey"] = HOST_KEY
    return lambda chosen: boot_update.update_image(chosen, session, backend, NO_TANG)


class TestRecordNamedAfterTheImage:
    @pytest.mark.parametrize(("luks_uuid", "other"), [("", "legacy"), ("disk-b", "other")])
    def test_its_name_creates_it_beside_another(self, update, home, luks_uuid, other):
        _save_records(home, luks_uuid, other)
        before = _contents(unlock.records_dir(home))
        update(make_options(add_tor_unlock=True, unlock_target="pi"))
        after = _contents(unlock.records_dir(home))
        created = json.loads(after.pop("pi.json"))
        assert (created["target"], created["luks_uuid"]) == (KEPT_ONION, DISK_UUID)
        assert after == before

    @pytest.mark.parametrize("target", ["pi", None])
    @pytest.mark.parametrize(
        "case",
        [
            ("pi", "{not json", r"repair or move away the unreadable records: \['pi'\]"),
            ("PI", '{"luks_uuid": "disk-b"}', "disk-b.*only in case.* this image its own hostname"),
            ("PI", "{}", r"only in case.* its own hostname.*: \['PI'\]\. Pick one with --unlock-t"),
        ],
    )
    def test_a_record_it_could_be_mixed_up_with_keeps_it_out(self, update, home, target, case):
        name, text, step = case
        records = unlock.records_dir(home)
        records.mkdir(parents=True)
        (records / f"{name}.json").write_text(text)
        with pytest.raises(LimError, match=step) as refused:
            update(make_options(add_tor_unlock=True, unlock_target=target))
        assert "--unlock-target pi" not in str(refused.value)
        assert not (home / backup.BACKUPS_SUBPATH).exists()
        assert _contents(records) == {f"{name}.json": text}

    def test_a_record_of_the_disk_under_another_name_keeps_it_out(self, update, home):
        _save_records(home, DISK_UUID, "renamed")
        with pytest.raises(LimError, match="this disk already has the record renamed"):
            update(make_options(add_tor_unlock=True, unlock_target="pi"))
        assert list(_contents(unlock.records_dir(home))) == ["renamed.json"]

    def test_without_tor_unlock_there_is_nothing_to_record(self, update, tmp_path, home, capsys):
        for _, target, _ in InitramfsToolsBackend().tor_files(tmp_path / "root"):
            target.unlink()
        _save_records(home, "disk-b", "other")
        update(make_options(rotate_host_keys=True, unlock_target="pi"))
        assert "nothing to record or pin" in capsys.readouterr().out
        assert list(_contents(unlock.records_dir(home))) == ["other.json"]

    def test_the_refusal_without_a_name_offers_a_run_that_creates_it(self, update, home):
        _save_records(home, "disk-b", "other")
        with pytest.raises(LimError) as refused:
            update(make_options(add_tor_unlock=True))
        offered = re.search(r"own hostname: --unlock-target (\S+)\.$", str(refused.value))[1]
        update(make_options(add_tor_unlock=True, unlock_target=offered))
        assert (unlock.records_dir(home) / "pi.json").is_file()

    def test_the_command_printed_after_a_failed_save_creates_and_pins_it(
        self, update, home, monkeypatch, capsys
    ):
        _save_records(home, "disk-b", "other")
        built = {"hostname": "pi", "target": KEPT_ONION, "key": "", "luks_uuid": DISK_UUID}
        keys, pubkey = unlock.PinKeys([HOST_KEY], []), new_key_file(home)

        def full_disk(*_args):
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

        with monkeypatch.context() as broken:
            broken.setattr(statefile, "write_atomic", full_disk)
            owner = unlock.pwd.getpwnam("op")
            assert not unlock.save_and_pin(owner, built, keys, pubkey, replace=False)
        printed = re.search(r"lim (--type boot-update .+) to record", capsys.readouterr().out)[1]
        update(from_args(cli.build_parser().parse_args(shlex.split(printed))))
        saved = json.loads((unlock.records_dir(home) / "pi.json").read_text())
        assert (saved["target"], saved["luks_uuid"]) == (KEPT_ONION, DISK_UUID)
        assert hostkeys.is_pinned(hostkeys.known_hosts_path(home), hostkeys.host_key_alias("pi"))
