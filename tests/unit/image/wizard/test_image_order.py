from dataclasses import replace
from unittest import mock

import pytest

from lim.core import device as device_module
from lim.core import ui, write_plan
from lim.core.device import Device
from lim.core.errors import LimError
from lim.image import setup
from lim.image.plan import DiskAnswers, ImagePlan, SystemAnswers
from lim.image.security import accounts
from lim.image.security.tang.options import NO_TANG
from tests._keys import PUBLIC_KEY

pytestmark = pytest.mark.usefixtures("fake_runner")

PHRASE, PASSWORD = "correct horse", "front door"
OWN_ANSWERS = {
    "arch": (["y", "n"], [PHRASE, PHRASE], []),
    "retropie": (["n"], [], ["y"]),
}


@pytest.fixture
def distribution():
    return "arch"


@pytest.fixture
def work(monkeypatch, tmp_path, distribution):
    begun = []

    def begin(plan: ImagePlan, *, again: bool) -> None:
        begun.append((plan, again))
        for ask in ("ask", "ask_secret"):
            monkeypatch.setattr(ui, ask, lambda text: pytest.fail(f"asked during the work: {text}"))

    def choose(plan: ImagePlan) -> None:
        plan.distribution, plan.raspberry_pi_version = distribution, "4"
        plan.image_name, plan.source_url = "pinned.img.gz", "http://h/pinned.img.gz"
        plan.image_folder = tmp_path

    (tmp_path / "pinned.img.gz").touch()
    monkeypatch.setattr(Device, "optimal_blocksize", property(lambda _self: "4096"))
    monkeypatch.setattr(setup.system, "is_root", lambda: True)
    monkeypatch.setattr(setup.cache, "prepare_image_folder", lambda _plan: None)
    monkeypatch.setattr(device_module, "select_unmounted_device", lambda: Device("sda"))
    monkeypatch.setattr(setup.choosers, "choose_linux_image", choose)
    monkeypatch.setattr(setup.verify, "confirm_unverified", lambda _plan: None)
    monkeypatch.setattr(setup.verify, "verify_image", lambda _plan: None)
    monkeypatch.setattr(setup.transfer, "download_image", begin)
    return begun


@pytest.fixture
def every_answer(answers, home, distribution):
    key = home / "id.pub"
    key.write_text(PUBLIC_KEY)
    encryption, passphrase, case = OWN_ANSWERS[distribution]
    disk = ("y", "ext4", *passphrase, "y", "7")
    passwords = (PASSWORD, "typo", PASSWORD, PASSWORD)
    system = ("~/id.pub", "y", "y", *passwords, "my-pi", "y", *case)
    answers("sda", "linux", *encryption, "y", *disk, *system)
    return key


@pytest.mark.parametrize(("distribution", "passphrase"), [("arch", PHRASE), ("retropie", None)])
def test_every_question_comes_before_the_work(work, answers, every_answer, monkeypatch, passphrase):
    done = []
    monkeypatch.setattr(
        setup, "_work_on_the_disk", lambda _plan, _session, *rest: done.append(rest[:2])
    )
    setup.run_setup(NO_TANG)
    assert answers.ended == ["last_question"]
    [(plan, again)] = work
    [(on_disk, on_system)] = done
    assert again is True
    encrypted = passphrase is not None
    assert (plan.encrypt_system, plan.tor_unlock) == (encrypted, False)
    assert plan.root_filesystem == "ext4"
    assert on_disk == DiskAnswers(written=True, passphrase=passphrase, wipe=True, zeros=7 * 4096)
    assert on_system == SystemAnswers(
        public_key_path=str(every_answer),
        rename_user=True,
        sudo_rights=True,
        password=PASSWORD,
        hostname="my-pi",
        update=True,
        retroflag=not encrypted,
    )


@pytest.mark.usefixtures("every_answer")
def test_an_image_that_is_not_authentic_never_reaches_the_disk(work, monkeypatch):
    def refuse(plan: ImagePlan) -> None:
        assert work == [(plan, True)]
        raise LimError(plan.image_name)

    monkeypatch.setattr(setup.verify, "verify_image", refuse)
    monkeypatch.setattr(setup, "_work_on_the_disk", lambda *_collected: pytest.fail("written"))
    with pytest.raises(LimError, match=r"pinned\.img\.gz"):
        setup.run_setup(NO_TANG)


@pytest.mark.usefixtures("work", "every_answer")
@pytest.mark.parametrize("url", [None, "http://10.8.0.1:7500"])
def test_with_tang_lim_says_that_clevis_can_ask_and_what_unlocks_the_disk(
    monkeypatch, answers, capsys, url
):
    monkeypatch.setattr(setup, "_work_on_the_disk", lambda *_collected: None)
    setup.run_setup(replace(NO_TANG, url=url))
    assert (answers.ended == ["last_question_but_the_passphrase"]) is (url is not None)
    assert ("Tang" in capsys.readouterr().out.splitlines()[-1]) is (url is not None)


@pytest.mark.usefixtures("work", "every_answer")
def test_no_answer_that_is_secret_reaches_the_screen(monkeypatch, capsys):
    monkeypatch.setattr(setup, "_work_on_the_disk", print)
    setup.run_setup(NO_TANG)
    said = capsys.readouterr().out
    assert "my-pi" in said
    assert PHRASE not in said
    assert PASSWORD not in said


@pytest.mark.parametrize(
    ("shipped", "rename", "user"),
    [
        ("alarm", True, "administrator"),
        ("alarm", False, "alarm"),
        ("administrator", True, "administrator"),
    ],
)
def test_the_login_user_gets_the_name_that_was_asked_for(
    tmp_path, fake_runner, shipped, rename, user
):
    (tmp_path / "home" / shipped).mkdir(parents=True)
    assert accounts.select_target_user(tmp_path, rename=rename) == (shipped, user)
    assert bool(fake_runner.find("mv")) is (shipped != user)


@pytest.mark.parametrize("rename", [True, False])
def test_lim_never_guesses_which_login_user_is_meant(tmp_path, fake_runner, rename):
    for user in ("alice", "pi"):
        (tmp_path / "home" / user).mkdir(parents=True)
    with pytest.raises(LimError, match="alice, pi"):
        accounts.select_target_user(tmp_path, rename=rename)
    assert fake_runner.commands() == []


@pytest.mark.usefixtures("work")
@pytest.mark.parametrize("distribution", ["retropie"])
@pytest.mark.parametrize("configured", [True, False])
@pytest.mark.parametrize("kind", ["crypto_LUKS", "ext4"])
def test_cryptsetup_is_announced_only_for_a_kept_disk_that_lim_opens(
    answers, fake_runner, monkeypatch, kind, configured
):
    monkeypatch.setattr(setup, "_configures_image", lambda _plan: configured)
    fake_runner.outputs["-s TYPE"] = kind
    system = ["ext4", *[""] * 3, PASSWORD, PASSWORD, *[""] * 3]
    answers("sda", "linux", "n", "n", "n", *(system if configured else []))
    with mock.patch.object(setup, "_work_on_the_disk"):
        setup.run_setup(NO_TANG)
    opens = configured and kind == "crypto_LUKS"
    assert answers.ended == ["last_question_but_the_passphrase" if opens else "last_question"]
    assert ("cryptsetup" in fake_runner.required) is opens


@pytest.mark.parametrize(
    ("kept", "url", "programs"),
    [
        (True, None, ["cryptsetup"]),
        (True, "http://10.8.0.1:7500", ["cryptsetup", "clevis"]),
        (False, "http://10.8.0.1:7500", ["clevis"]),
    ],
)
def test_lim_names_each_program_that_can_still_ask(fake_runner, monkeypatch, kept, url, programs):
    told = []
    monkeypatch.setattr(ui, "last_question_but_the_passphrase", lambda *who: told.append(who))
    fake_runner.outputs["-s TYPE"] = "crypto_LUKS"
    session = setup.ImageSession(Device("sda"))
    setup._tell_who_still_asks(session, replace(NO_TANG, url=url), kept=kept)
    [(path, askers)] = told
    assert path == "/dev/sda2"
    assert all(name in asker for name, asker in zip(programs, askers, strict=True))


@pytest.mark.parametrize("encrypted", [True, False])
def test_only_an_encrypted_system_is_said_to_wait_for_its_passphrase(capsys, encrypted):
    setup._tell_how_it_starts(ImagePlan(encrypt_system=encrypted), NO_TANG)
    assert (write_plan.HOW_IT_STARTS in capsys.readouterr().out) is encrypted


def test_a_failure_of_image_is_left_to_the_report_after_the_clean_up(monkeypatch, capsys):
    session = mock.MagicMock()
    monkeypatch.setattr(setup, "_write_image", mock.Mock(side_effect=LimError("broken cable")))
    written = DiskAnswers(written=True, passphrase=None, wipe=False, zeros=0)
    with pytest.raises(LimError, match="broken cable"):
        setup._work_on_the_disk(ImagePlan(), session, written, None, NO_TANG)
    session.destructor.assert_called_once()
    assert "broken cable" not in capsys.readouterr().out


def test_a_disk_that_was_no_luks_after_all_is_not_configured(fake_runner, monkeypatch, tmp_path):
    configured = []
    monkeypatch.setattr(setup.ImageSession, "make_working_folder", lambda _session: None)
    monkeypatch.setattr(setup.ImageSession, "make_mount_folders", lambda _session: None)
    monkeypatch.setattr(setup.ImageSession, "destructor", lambda _session: None)
    monkeypatch.setattr(setup, "configure_raspberry_image", lambda *_a: configured.append(_a))
    fake_runner.outputs["-s TYPE"] = "ext4"
    plan = ImagePlan(distribution="arch", encrypt_system=True, image_folder=tmp_path)
    kept = DiskAnswers(written=False, passphrase=None, wipe=False, zeros=0)
    with pytest.raises(LimError, match="not LUKS"):
        setup._work_on_the_disk(plan, setup.ImageSession(Device("sda")), kept, "any", NO_TANG)
    assert configured == []
