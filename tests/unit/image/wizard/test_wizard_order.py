import os
import pwd
from unittest import mock

import pytest

from lim.core.device import Device
from lim.core.errors import LimError
from lim.image import wizard
from lim.image.plan import ImagePlan
from tests._keys import PUBLIC_KEY
from tests.unit.image.wizard._wizard_stubs import stub_image_steps


@pytest.fixture
def chosen(tmp_path, monkeypatch):
    entry = pwd.struct_passwd(("op", "x", os.getuid(), os.getgid(), "", str(tmp_path), "/bin/sh"))
    disks = []

    def choose_image(plan: ImagePlan) -> None:
        plan.distribution = "raspios"
        plan.image_name = "pi.img.xz"

    def choose_disk() -> Device:
        disks.append("sda")
        return Device("sda")

    stub_image_steps(monkeypatch, choose_image, entry)
    monkeypatch.setattr(wizard, "_select_target", choose_disk)
    return disks


def _refuse(_checked):
    raise LimError("install it first")


@pytest.mark.parametrize("check", ["crossarch.ensure_ready", "tools.require_for_the_new_system"])
def test_a_machine_that_cannot_build_is_told_before_the_disk_question(
    chosen, answers, monkeypatch, check
):
    module, function = check.split(".")
    monkeypatch.setattr(getattr(wizard, module), function, _refuse)
    answers("y")
    with pytest.raises(LimError, match="install it first"):
        wizard.run_guided(None, auto_confirm=False)
    assert chosen == []


@pytest.mark.parametrize(
    "image", [{"distribution": "retropie", "raspberry_pi_version": "4"}, {"distribution": "torbox"}]
)
def test_an_image_lim_cannot_encrypt_is_refused_before_the_disk_question(
    chosen, answers, monkeypatch, image
):
    choosers = wizard.choosers
    monkeypatch.setattr(choosers, "choose_linux_image", lambda plan: vars(plan).update(image))
    answers("y")
    with pytest.raises(LimError, match=f"cannot encrypt {image['distribution']}"):
        wizard.run_guided(None, auto_confirm=False)
    assert chosen == []


def test_the_build_gets_every_answer_and_asks_nothing(chosen, answers, monkeypatch, tmp_path):
    built = []
    key = tmp_path / "id.pub"
    key.write_text(PUBLIC_KEY)
    monkeypatch.setattr(wizard, "_execute", lambda _plan, collected: built.append(collected))
    password = ("", "", "door", "back door", "door", "door")
    answers("y", "pi4", *password, "", str(key), "", "horse", "typo", "horse", "horse")
    wizard.run_guided(None, auto_confirm=False)
    assert answers.ended == ["last_question"]
    [collected] = built
    assert chosen == ["sda"]
    assert (collected.hostname, collected.login_user) == ("pi4", "pi")
    assert (collected.login_password, collected.luks_passphrase) == ("door", "horse")
    assert collected.pubkey == key


def test_guided_asks_for_another_key_when_dropbear_would_refuse_it(
    answers, monkeypatch, tmp_path, chosen
):
    built, good, wrong = [], tmp_path / "good.pub", tmp_path / "wrong.pub"
    good.write_text(PUBLIC_KEY)
    wrong.write_text(f'from="10.0.0.0/8" {PUBLIC_KEY}')
    monkeypatch.setattr(wizard, "_execute", lambda _plan, collected: built.append(collected))
    answers("y", "pi4", "pi", "door", "door", str(wrong), str(good), "horse", "horse")
    wizard.run_guided(None, auto_confirm=False)
    assert chosen == ["sda"]
    assert [collected.pubkey for collected in built] == [good]


def test_a_no_at_the_start_builds_nothing(chosen, answers, monkeypatch):
    monkeypatch.setattr(wizard, "_execute", lambda *_a: pytest.fail("built without a yes"))
    answers("")
    wizard.run_guided(None, auto_confirm=False)
    assert chosen == []


@pytest.fixture
def build(monkeypatch):
    session = mock.MagicMock()
    monkeypatch.setattr(wizard, "ImageSession", lambda _device: session)
    for step in (
        "transfer",
        "verify",
        "configure_encryption",
        "install_packages",
        "_build_authorized_keys",
        "_apply_system_config",
        "_configure_login_user",
        "_save_unlock_record",
        "get_backend",
    ):
        monkeypatch.setattr(wizard, step, mock.MagicMock())
    return session


def test_the_disk_is_called_ready_only_after_the_clean_up(build, capsys):
    wizard._save_unlock_record.return_value = False
    build.destructor.side_effect = lambda: print("cleaned up")
    wizard._execute(mock.MagicMock(), mock.MagicMock())
    said = capsys.readouterr().out
    assert said.index("Then log in") < said.index("cleaned up") < said.index("image is ready")


def test_a_disk_that_stays_open_does_not_hide_how_to_log_in(build, capsys):
    wizard._save_unlock_record.return_value = False
    build.destructor.side_effect = LimError("still mounted")
    with pytest.raises(LimError, match="still mounted"):
        wizard._execute(mock.MagicMock(), mock.MagicMock())
    said = capsys.readouterr().out
    assert "Then log in" in said
    assert "image is ready" not in said


def test_a_guided_build_drops_what_the_disk_held_before(build):
    seen = []
    wizard.transfer.transfer_image.side_effect = lambda _plan, session: seen.append(
        session.drops_old_signatures
    )
    build.drops_old_signatures = False
    wizard._save_unlock_record.return_value = False
    wizard._execute(mock.MagicMock(), mock.MagicMock())
    assert seen == [True]


def test_a_failure_of_guided_is_left_to_the_report_after_the_clean_up(build, capsys):
    wizard.transfer.transfer_image.side_effect = LimError("broken cable")
    with pytest.raises(LimError, match="broken cable"):
        wizard._execute(mock.MagicMock(), mock.MagicMock())
    build.destructor.assert_called_once()
    assert "broken cable" not in capsys.readouterr().out


@pytest.mark.parametrize("command", ["", "cryptroot-unlock"])
@pytest.mark.parametrize("recorded", [True, False])
def test_summary_names_only_ways_that_ask_for_the_passphrase(tmp_path, capsys, command, recorded):
    answers = wizard._Answers(
        "op", Device("sda"), tmp_path / "id.pub", "pi", "pi", "", "", replace_record=False
    )
    wizard._print_summary(answers, "pi", "x.onion", command, recorded=recorded)
    said = capsys.readouterr().out
    assert ("remote-unlock" in said) is recorded
    assert (f"ssh -t boot.pi {command}" in said) is (recorded and bool(command))
