import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from lim import cli
from lim.core.device import Device
from lim.image import wizard
from lim.image.security import unlock
from lim.image.session import ImageSession


class _StubBackend:
    def unlock_command(self):
        return "cryptroot-unlock"

    def host_public_keys(self, _root):
        return ["ssh-ed25519 HOSTKEY"]


@pytest.fixture
def guided(tmp_path, answers, monkeypatch):
    home = tmp_path / "home"
    entry = SimpleNamespace(pw_dir=str(home), pw_uid=os.getuid(), pw_gid=os.getgid())
    pubkey = tmp_path / "id.pub"
    pubkey.write_text("ssh-ed25519 AAAA user@host\n")
    record = unlock.records_dir(home) / "box.json"
    record.parent.mkdir(parents=True)
    executed = []
    monkeypatch.setattr("builtins.input", lambda *_args: "")
    monkeypatch.setattr(cli.system, "ensure_root", lambda: None)
    monkeypatch.setattr(wizard, "_intro", lambda: None)
    monkeypatch.setattr(
        wizard.choosers, "choose_linux_image", lambda plan: setattr(plan, "distribution", "raspios")
    )
    monkeypatch.setattr(wizard.verify, "confirm_unverified", lambda _plan: None)
    monkeypatch.setattr(wizard, "_select_target", lambda: Device("sda"))
    monkeypatch.setattr(wizard.cache, "prepare_image_folder", lambda _plan: "kevin")
    monkeypatch.setattr(wizard.pwd, "getpwnam", lambda _user: entry)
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


def test_auto_confirm_refuses_before_any_device_write(guided):
    guided.record.write_text('{"luks_uuid": "uuid-old", "target": "old.onion"}\n')
    before = guided.record.read_text()
    with pytest.raises(SystemExit):
        guided.run(["--auto-confirm"], ["box"])
    assert guided.executed == []
    assert guided.record.read_text() == before


def test_no_existing_record_asks_no_replace_question(guided):
    guided.run([], ["box"])
    [(_plan, collected)] = guided.executed
    assert (collected.hostname, collected.login_user) == ("box", "pi")
