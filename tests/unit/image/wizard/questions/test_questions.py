import base64

import pytest

from lim.core import device as device_module
from lim.core.device import Device
from lim.image import raspberry, setup
from lim.image.acquire import choosers, questions, tools
from lim.image.plan import ImagePlan
from lim.image.security.tang.options import NO_TANG
from tests._keys import PUBLIC_KEY, PUBLIC_KEYS

BLOB = PUBLIC_KEY.split()[1]
PRIVATE_KEY = "-----BEGIN OPENSSH PRIVATE KEY-----\nb3Bl\n"
POINT = base64.b64decode((PUBLIC_KEYS / "p256.pub").read_text().split()[1])[-65:]


def _blob(*parts):
    return base64.b64encode(
        b"".join(len(part).to_bytes(4, "big") + part for part in parts)
    ).decode()


@pytest.fixture
def key(home):
    path = home / ".ssh/id.pub"
    path.parent.mkdir()
    path.write_text(PUBLIC_KEY)
    return path


def test_the_home_folder_is_the_one_of_the_user_who_started_lim(key, answers):
    answers("~/.ssh/id.pub")
    assert questions.ask_public_key("key", required=True) == key


def test_a_relative_key_path_is_kept_whole(key, answers, monkeypatch):
    monkeypatch.chdir(key.parent)
    answers("id.pub")
    assert questions.ask_public_key("key", required=True) == key


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("missing", None),
        ("id", PRIVATE_KEY),
        ("both", PRIVATE_KEY + PUBLIC_KEY),
        ("notes.txt", "no key here\n"),
        ("old.pub", "ssh-dss AAAAB3NzaC1kc3MAAAACMTI= user@host\n"),
        ("comment.pub", f"# {PUBLIC_KEY}"),
        ("cut.pub", f"ssh-ed25519 {BLOB[:-4]}\n"),
        ("other.pub", f"ssh-rsa {BLOB}\n"),
        ("empty.pub", "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5\n"),
        ("short.pub", "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAAXg=\n"),
        ("none.pub", "ssh-ed25519 user@host\n"),
        ("curve.pub", f"ecdsa-sha2-nistp256 {_blob(b'ecdsa-sha2-nistp256', b'nistp384', POINT)}\n"),
        ("known_hosts", f"pi.local {PUBLIC_KEY}"),
        ("list.txt", f"- {PUBLIC_KEY}"),
        ("web.pub", f"\u00a0{PUBLIC_KEY}"),
        ("slash.pub", f'command="echo in\\" {PUBLIC_KEY}'),
        ("option.pub", f"invalid-option {PUBLIC_KEY}"),
        ("authority.pub", f"cert-authority {PUBLIC_KEY}"),
        ("quote.pub", f'command="echo hi {PUBLIC_KEY}'),
        ("${HOME}.pub", PUBLIC_KEY),
    ],
)
def test_a_path_without_a_public_key_is_asked_again(key, answers, name, content):
    wrong = key.with_name(name)
    if content is not None:
        wrong.write_text(content)
    answers(str(wrong), str(key))
    assert questions.ask_public_key("key", required=True) == key


def test_a_key_that_later_steps_cannot_read_is_asked_again(key, answers):
    latin = key.with_name("latin.pub")
    latin.write_bytes(PUBLIC_KEY.replace("lim-e2e", "Jürgen").encode("latin-1"))
    answers(str(latin), str(key))
    assert questions.ask_public_key("key", required=True) == key


@pytest.mark.parametrize(
    "before", ["# my laptop\n\n", 'command="echo \\"hi\\"",no-pty ', 'from="10.0.0.0/8",restrict ']
)
def test_a_key_may_have_a_comment_above_and_options_before_it(key, answers, before):
    key.write_text(before + PUBLIC_KEY)
    answers(str(key))
    assert questions.ask_public_key("key", required=True) == key


@pytest.mark.parametrize(
    ("kind", "numbers"),
    [
        ("ssh-rsa", [b"\1\0\1", bytes(385)]),
        ("ecdsa-sha2-nistp256", [b"nistp256", POINT]),
        ("sk-ssh-ed25519@openssh.com", [bytes(32), b"ssh:"]),
        ("sk-ecdsa-sha2-nistp256@openssh.com", [b"nistp256", POINT, b"ssh:"]),
    ],
)
def test_every_other_kind_of_key_is_taken_too(key, answers, kind, numbers):
    key.write_text(f"{kind} {_blob(kind.encode(), *numbers)} me@laptop\n")
    answers(str(key))
    assert questions.ask_public_key("key", required=True) == key


@pytest.mark.usefixtures("home")
def test_only_an_optional_key_can_be_skipped(key, answers):
    answers("")
    assert questions.ask_public_key("key", required=False) is None
    answers("", str(key))
    assert questions.ask_public_key("key", required=True) == key


def test_encrypted_system_asks_again_for_a_key_before_the_device_is_written(
    key, answers, fake_runner, monkeypatch
):
    collected = []

    def chosen(plan):
        plan.distribution, plan.image_name = "raspios", "pi.img.xz"
        plan.raspberry_pi_version = "4"
        plan.encrypt_system = True

    monkeypatch.setattr(setup.system, "is_root", lambda: True)
    monkeypatch.setattr(setup.cache, "prepare_image_folder", lambda _plan: None)
    monkeypatch.setattr(device_module, "select_unmounted_device", lambda: Device("sda"))
    monkeypatch.setattr(setup, "_choose_image", chosen)
    monkeypatch.setattr(Device, "optimal_blocksize", property(lambda _self: "4096"))
    monkeypatch.setattr(setup.transfer, "download_image", lambda _plan, **_again: None)
    monkeypatch.setattr(setup.verify, "verify_image", lambda _plan: None)
    monkeypatch.setattr(setup, "_work_on_the_disk", lambda *work: collected.append(work[3]))
    disk = ("sda", "y", "ext4", "horse", "horse", "N", "N")
    answers(*disk, "", str(key), "N", "N", "", "", "N")
    setup.run_setup(NO_TANG)
    assert [system.public_key_path for system in collected] == [str(key)]
    assert {command[0] for command in fake_runner.commands()} == {"lsblk"}


@pytest.mark.parametrize("refused", ["root", "daemon", "www-data", "Anna", "two words", "1st"])
def test_a_login_name_the_system_refuses_is_asked_again(answers, refused):
    answers(refused, "anna")
    assert questions.ask_login_user() == "anna"


def test_enter_takes_the_offered_login_name(answers):
    answers("")
    assert questions.ask_login_user() == "pi"


def test_a_button_of_the_case_needs_wget(answers, fake_runner):
    answers("", "", "", "door", "door", "", "", "y")
    raspberry.ask_about_the_system(ImagePlan(distribution="retropie"), written=True)
    assert fake_runner.required == ["wget"]


def test_a_file_name_cannot_fake_a_line_of_lim(answers, tmp_path, capsys):
    (tmp_path / "x\n[QUESTION]: \x1b[2J").touch()
    (tmp_path / "windows.iso").touch()
    answers("windows.iso")
    choosers.choose_local_image(ImagePlan(image_folder=tmp_path))
    said = capsys.readouterr().out
    assert "\n[QUESTION]" not in said
    assert "\x1b[2J" not in said


def test_a_ready_made_image_needs_no_file_system(answers):
    answers("ext5", "")
    assert questions.ask_file_system(ImagePlan(distribution="torbox"), written=True) == ""


ENCRYPTED = {"cryptsetup", "fdisk", "mkfs.vfat", "mkfs.ext4"}


@pytest.mark.parametrize(
    ("image", "needed"),
    [
        ({"distribution": "torbox", "image_name": "t.gz"}, {"gunzip"}),
        ({"distribution": "torbox", "image_name": "t.gz", "source_url": "u"}, {"gunzip", "wget"}),
        (
            {"distribution": "raspios", "image_name": "p.xz", "encrypt_system": True},
            {"unxz"} | ENCRYPTED,
        ),
        (
            {"distribution": "arch", "image_name": "a.tar.gz", "encrypt_system": True},
            {"bsdtar"} | ENCRYPTED,
        ),
    ],
)
def test_the_tools_a_build_needs_are_checked(fake_runner, tmp_path, image, needed):
    plan = ImagePlan(image_folder=tmp_path, root_filesystem="ext4", **image)
    tools.require_for_the_new_system(plan)
    assert sorted(fake_runner.required) == sorted(needed)


def test_a_hostname_over_the_limit_is_told_the_limit_and_asked_again(answers, capsys):
    longest = "h" * 250
    answers(f"{longest}h", longest)
    assert questions.ask_hostname("name", required=True) == longest
    assert "at most 250" in capsys.readouterr().out
