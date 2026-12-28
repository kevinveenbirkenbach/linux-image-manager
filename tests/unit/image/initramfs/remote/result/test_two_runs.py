import hashlib
from pathlib import Path

import pytest

from lim.core import ui
from lim.core.errors import LimError
from lim.image.initramfs.update import register, remote, remote_target
from lim.image.security import unlock
from tests.unit.image.initramfs._boot_update_image import KEPT_ONION, make_options
from tests.unit.image.initramfs.remote._fakes import (
    pin_system,
    read_record,
    remote_mode,
    saved_record,
)
from tests.unit.image.initramfs.remote.result._target import (
    MODE,
    ROTATE,
    lose_the_result,
    pending,
)


def test_a_second_run_for_the_same_device_is_refused_before_it_sends_anything(target, fake_ssh):
    with (
        remote_target.only_run("pi", check=False),
        pytest.raises(LimError, match="updates pi right now"),
    ):
        remote.update_remote(make_options(**ROTATE), MODE)
    assert fake_ssh.commands() == []
    assert pending(target.home) == []
    remote.update_remote(make_options(**ROTATE), MODE)
    assert target.rotations()


def test_a_name_of_the_greatest_length_runs_a_remote_update(target):
    longest = "h" * 250
    saved_record(target.home, longest, {"target": KEPT_ONION, "key": "/k", "luks_uuid": "disk-a"})
    pin_system(target.home, longest)
    mode = remote_mode(longest, KEPT_ONION, "op")
    with (
        remote_target.only_run(longest, check=False),
        pytest.raises(LimError, match=f"updates {longest} right now"),
    ):
        remote.update_remote(make_options(**ROTATE), mode)
    remote.update_remote(make_options(**ROTATE), mode)
    assert target.rotations()
    saved = unlock.read_record(unlock.records_dir(target.home) / f"{longest}.json")
    assert saved["unlock_command"] == "cryptroot-unlock"
    assert pending(target.home) == []
    with remote_target.only_run("h" * 253, check=False):
        pass


def test_a_name_that_equals_the_hash_of_a_long_one_shares_nothing_with_it(target):
    longest = "h" * 250
    twin = hashlib.sha256(longest.encode()).hexdigest()
    asked = make_options(**ROTATE)
    tokens = {remote_target.request_token(name, asked) for name in (longest, twin)}
    assert len(tokens) == len(pending(target.home)) == 2
    with (
        remote_target.only_run(longest, check=False),
        remote_target.only_run(twin, check=False),
    ):
        pass


def test_a_request_noted_by_an_older_version_is_found_again(target):
    asked = make_options(**ROTATE)
    token = remote_target.request_token("pi", asked)
    noted = unlock.read_record(unlock.records_dir(target.home) / "pi.pending")
    assert list(noted.values()) == [token]
    assert remote_target.request_token("pi", asked) == token


def test_records_behind_a_link_stop_no_update(target):
    records = unlock.records_dir(target.home)
    elsewhere = target.home / "elsewhere"
    records.rename(elsewhere)
    records.symlink_to(elsewhere)
    remote.update_remote(make_options(**ROTATE), MODE)
    assert target.rotations()


def test_a_check_waits_for_no_other_run(target):
    with remote_target.only_run("pi", check=False):
        remote.update_remote(make_options(check=True), MODE)
    assert target.output


@pytest.mark.usefixtures("target")
def test_the_question_about_the_reboot_holds_no_other_run_up(monkeypatch):
    asked = []

    def another_run(question):
        with remote_target.only_run("pi", check=False):
            asked.append(question)
        return False

    monkeypatch.setattr(ui, "confirm", another_run)
    remote.update_remote(make_options(**ROTATE), MODE)
    assert len(asked) == 1


def test_a_note_that_cannot_be_deleted_is_named_and_the_keys_are_saved(target, monkeypatch, capsys):
    unlink = Path.unlink

    def refuse_the_note(path, **options):
        if path.suffix == ".pending":
            raise PermissionError(13, "Permission denied")
        unlink(path, **options)

    monkeypatch.setattr(Path, "unlink", refuse_the_note)
    remote.update_remote(make_options(**ROTATE), MODE)
    [note] = pending(target.home)
    assert f"Could not remove {note}" in capsys.readouterr().out
    assert read_record(target.home)["unlock_command"] == "cryptroot-unlock"


def test_the_plugged_in_disk_leads_back_after_ssh_refused_the_new_system_key(target, fake_ssh):
    lose_the_result(target, **ROTATE)
    once = target.rotations()
    fake_ssh.codes["python3"] = remote.SSH_FAILED
    with pytest.raises(LimError, match="SSH to"):
        remote.update_remote(make_options(**ROTATE), MODE)
    assert target.rotations() == once
    result = register.result_of(target.backend, target.root, KEPT_ONION)
    register.register(make_options(**ROTATE), ("pi", read_record(target.home)), result)
    assert pending(target.home) == []
    fake_ssh.codes.clear()
    remote.update_remote(make_options(**ROTATE), MODE)
    assert target.rotations() == 2 * once
