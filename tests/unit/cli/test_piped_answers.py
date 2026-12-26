import io
import sys
from functools import partial
from types import SimpleNamespace

import pytest

from lim import cli
from lim.core import device, luks, ui
from lim.image import backup, setup, wizard
from lim.image.acquire import choosers, questions
from lim.image.plan import ImagePlan
from lim.image.security import remote_unlock, unlock
from lim.storage import raid1

REFUSED, NEXT, REST = "no/answer!", "horse battery", "staple"
SDA = SimpleNamespace(path="/dev/sda", optimal_blocksize="4096")
RECORDS = [("pi", {"target": "x.onion"})]
ONE_LINE = {
    "a disk": device.select_device,
    "zeros": lambda: device.ask_zeros(SDA),
    "yes or no": lambda: ui.confirm("Encrypt?"),
    "an entry of a list": lambda: choosers.choose_linux_image(ImagePlan()),
    "an image file": lambda: choosers.choose_local_image(ImagePlan()),
    "a public key": lambda: questions.ask_public_key("Key:", required=True),
    "a hostname": lambda: questions.ask_hostname("Hostname:", required=True),
    "a login name": questions.ask_login_user,
    "a file system": lambda: questions.ask_file_system(ImagePlan(), written=True),
    "a saved device": lambda: remote_unlock._select_record(RECORDS),
    "a private key": remote_unlock._ask_key,
}
EMPTY = {
    "a backup file": lambda: backup._ask_image("Name.", "saves it in"),
    "an operating system": setup._ask_operating_system,
    "an address": lambda: remote_unlock._typed_device("advice"),
    "a new passphrase": lambda: luks.ask_new_passphrase("for the test"),
}


@pytest.fixture
def piped(monkeypatch, capsys):
    def run(question, *lines: str) -> tuple[int, str, str]:
        pipe = io.StringIO("".join(f"{line}\n" for line in lines))
        monkeypatch.setattr(sys, "stdin", pipe)
        command = cli.Command(lambda *_args, **_options: question(), "d", needs_root=False)
        monkeypatch.setitem(cli.COMMANDS, "single", command)
        with pytest.raises(SystemExit) as stopped:
            cli.main(["--type", "single", "--auto-confirm"])
        return stopped.value.code, capsys.readouterr().out, pipe.read()

    return run


@pytest.mark.usefixtures("fake_runner")
@pytest.mark.parametrize("question", ONE_LINE.values(), ids=ONE_LINE.keys())
def test_a_piped_answer_lim_cannot_use_is_not_shown_and_ends_it(piped, question):
    code, said, left = piped(question, REFUSED, NEXT)
    assert (code, left) == (1, f"{NEXT}\n")
    assert ui.NOT_FROM_A_PIPE in said
    assert REFUSED not in said


@pytest.mark.parametrize("question", EMPTY.values(), ids=EMPTY.keys())
def test_an_empty_piped_answer_never_takes_the_next_line(piped, question):
    code, said, left = piped(question, "", NEXT)
    assert (code, left) == (1, f"{NEXT}\n")
    assert ui.NOT_FROM_A_PIPE in said


@pytest.mark.usefixtures("fake_runner")
@pytest.mark.parametrize(
    ("question", "typed"),
    [(device.select_whole_disk, ["sda1"]), (raid1._select_devices, ["sda", "sda"])],
)
def test_a_piped_disk_that_does_not_fit_takes_no_other_line(
    piped, monkeypatch, tmp_path, question, typed
):
    (tmp_path / "sda1/partition").mkdir(parents=True)
    monkeypatch.setattr(device, "SYS_CLASS_BLOCK_PATH", tmp_path)
    monkeypatch.setattr(device, "is_block_device", lambda _path: True)
    code, said, left = piped(question, *typed, NEXT)
    assert (code, left) == (1, f"{NEXT}\n")
    assert ui.NOT_FROM_A_PIPE in said


@pytest.mark.parametrize("typed", [["pi", "n"], ["PI"]])
def test_a_piped_hostname_with_a_record_takes_no_other_hostname(piped, home, typed):
    record = unlock.records_dir(home) / "pi.json"
    record.parent.mkdir(parents=True)
    record.write_text("{}")
    question = partial(wizard._ask_hostname, "op", auto_confirm=False)
    code, said, left = piped(question, *typed, NEXT)
    assert (code, left) == (1, f"{NEXT}\n")
    assert ui.NOT_FROM_A_PIPE in said


UNREADABLE = {
    "a secret": (lambda: ui.ask_secret("Secret:"), "horse\udcff"),
    "a plain answer": (lambda: ui.ask("Name:"), "horse\ud800"),
}
NEW_PASSWORDS = {
    "of the login user": questions.ask_login_password,
    "that may be left out": lambda: ui.ask_new_secret("New:", "Again:", required=False),
}


@pytest.mark.parametrize(("question", "line"), UNREADABLE.values(), ids=UNREADABLE.keys())
def test_a_piped_line_lim_cannot_read_is_not_shown_and_ends_it(piped, question, line):
    code, said, left = piped(question, line, NEXT)
    assert (code, left) == (1, f"{NEXT}\n")
    assert ui.NOT_FROM_A_PIPE in said
    assert "horse" not in said.replace(NEXT, "")


@pytest.mark.parametrize("question", NEW_PASSWORDS.values(), ids=NEW_PASSWORDS.keys())
def test_two_piped_passwords_that_differ_are_not_asked_again(piped, question):
    code, said, left = piped(question, REFUSED, NEXT, REST)
    assert (code, left) == (1, f"{REST}\n")
    assert ui.NOT_FROM_A_PIPE in said
    assert not any(secret in said for secret in (REFUSED, NEXT, REST))


@pytest.mark.usefixtures("registry")
def test_a_piped_second_disk_at_boot_that_is_the_first_takes_no_other_line(
    piped, monkeypatch, fake_runner
):
    monkeypatch.setattr(device, "is_block_device", lambda _path: True)
    fake_runner.success_by_fragment["isLuks /dev/sda"] = True
    fake_runner.outputs["luksDump"] = "UUID: aaaaaaaa-0000-4000-8000-000000000001"
    code, said, left = piped(raid1._select_targets, "sda", "sda", NEXT)
    assert (code, left) == (1, f"{NEXT}\n")
    assert ui.NOT_FROM_A_PIPE in said


@pytest.mark.parametrize("second", [NEXT, "x" * 600])
def test_a_piped_passphrase_that_does_not_fit_is_not_shown(piped, second):
    first = second if len(second) > luks.MAX_TYPED_BYTES else REFUSED
    code, said, left = piped(EMPTY["a new passphrase"], first, second, REST)
    assert (code, left) == (1, f"{REST}\n")
    assert ui.NOT_FROM_A_PIPE in said
    assert not any(secret in said for secret in (first, second, REST))
