import json
import os
import pwd
from pathlib import Path
from types import SimpleNamespace

import pytest

from lim import cli
from lim.core.device import Device
from lim.image import wizard
from lim.image.security import unlock
from lim.image.session import ImageSession
from tests.unit.image.wizard.wizard_stubs import stub_image_steps


class _StubBackend:
    def unlock_command(self):
        return "cryptroot-unlock"

    def host_public_keys(self, _root):
        return ["ssh-ed25519 HOSTKEY"]


@pytest.fixture
def guided(tmp_path, answers, monkeypatch):
    home = tmp_path / "home"
    entry = pwd.struct_passwd(("op", "x", os.getuid(), os.getgid(), "", str(home), "/bin/sh"))
    pubkey = tmp_path / "id.pub"
    pubkey.write_text("ssh-ed25519 AAAA user@host\n")
    record = unlock.records_dir(home) / "box.json"
    record.parent.mkdir(parents=True)
    executed = []
    monkeypatch.setattr("builtins.input", lambda *_args: "")
    monkeypatch.setattr(cli.system, "ensure_root", lambda: None)
    stub_image_steps(monkeypatch, lambda plan: setattr(plan, "distribution", "raspios"), entry)
    monkeypatch.setattr(wizard.crossarch, "ensure_ready", lambda _architecture: None)
    monkeypatch.setattr(wizard, "get_backend", lambda _distribution: _StubBackend())
    monkeypatch.setattr(
        wizard, "_execute", lambda plan, collected: executed.append((plan, collected))
    )

    def run(flags, hostname_replies):
        answers("y", *hostname_replies, "pi", "secret", "secret", str(pubkey))
        cli.main(["--type", "guided", *flags])

    return SimpleNamespace(record=record, executed=executed, run=run)


def _save_after_write(plan, collected, uuid):
    session = ImageSession(Device("sda"))
    session.root_partition_uuid = uuid
    session.root_mount_path = Path("/nonexistent")
    return wizard._save_unlock_record(plan, collected, session, collected.hostname, "new.onion")


def test_replace_answer_writes_and_replaces_the_record(guided):
    guided.record.write_text('{"luks_uuid": "uuid-old", "target": "old.onion"}\n')
    guided.run([], ["box", "y"])
    [(plan, collected)] = guided.executed
    assert collected.hostname == "box"
    assert _save_after_write(plan, collected, "uuid-new") is True
    saved = json.loads(guided.record.read_text())
    assert (saved["luks_uuid"], saved["target"]) == ("uuid-new", "new.onion")


def test_other_hostname_answer_reprompts_and_keeps_the_old_record(guided):
    guided.record.write_text('{"luks_uuid": "uuid-old", "target": "old.onion"}\n')
    before = guided.record.read_text()
    guided.run([], ["box", "N", "box2"])
    [(plan, collected)] = guided.executed
    assert collected.hostname == "box2"
    assert _save_after_write(plan, collected, "uuid-new") is True
    assert guided.record.read_text() == before
    assert guided.record.with_name("box2.json").is_file()


@pytest.mark.parametrize("name", ["box", "BOX"])
def test_record_another_run_saved_during_the_build_is_kept(guided, name):
    guided.run([], ["box"])
    [(plan, collected)] = guided.executed
    other = guided.record.with_name(f"{name}.json")
    other.write_text('{"luks_uuid": "uuid-other", "target": "other.onion"}\n')
    before = other.read_text()
    assert _save_after_write(plan, collected, "uuid-new") is False
    assert other.read_text() == before
    assert list(other.parent.iterdir()) == [other]


@pytest.mark.parametrize("name", ["box", "BOX"])
def test_auto_confirm_refuses_before_any_device_write(guided, name):
    saved = guided.record.with_name(f"{name}.json")
    saved.write_text('{"luks_uuid": "uuid-old", "target": "old.onion"}\n')
    before = saved.read_text()
    with pytest.raises(SystemExit):
        guided.run(["--auto-confirm"], ["box"])
    assert guided.executed == []
    assert saved.read_text() == before


def test_a_hostname_that_differs_only_in_case_from_a_saved_one_is_asked_again(guided):
    guided.record.with_name("BOX.json").write_text('{"luks_uuid": "uuid-old"}\n')
    guided.run([], ["box", "box2"])
    [(_plan, collected)] = guided.executed
    assert collected.hostname == "box2"


def test_blank_hostname_is_asked_again_before_the_record_check(guided):
    guided.run([], ["", "fresh"])
    [(_plan, collected)] = guided.executed
    assert (collected.hostname, collected.login_user) == ("fresh", "pi")


def test_no_existing_record_asks_no_replace_question(guided):
    guided.run([], ["box"])
    [(_plan, collected)] = guided.executed
    assert (collected.hostname, collected.login_user) == ("box", "pi")
