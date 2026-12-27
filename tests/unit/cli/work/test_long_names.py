import errno
import os
from pathlib import Path

import pytest

from lim import cli
from lim.image.acquire import choosers, questions
from lim.image.plan import ImagePlan

TOO_LONG = "x" * 300


def test_an_image_file_with_a_name_too_long_is_asked_again(tmp_path, answers, capsys):
    (tmp_path / "pi.img.xz").touch()
    plan = ImagePlan(image_folder=tmp_path)
    answers(TOO_LONG, "pi.img.xz")
    choosers.choose_local_image(plan)
    assert plan.image_name == "pi.img.xz"
    assert f"There is no file {tmp_path / TOO_LONG}" in capsys.readouterr().out


def test_a_key_file_lim_cannot_look_up_is_asked_again(tmp_path, answers):
    key = tmp_path / "id.pub"
    key.write_text("ssh-ed25519 AAAA user@host\n")
    answers(str(tmp_path / TOO_LONG), str(key))
    assert questions.ask_public_key("Key:", required=True) == key


def test_a_key_file_lim_may_not_read_is_asked_again(tmp_path, answers, monkeypatch, capsys):
    locked, key = tmp_path / "locked.pub", tmp_path / "id.pub"
    for path in (locked, key):
        path.write_text("ssh-ed25519 AAAA user@host\n")
    read = Path.read_text

    def denied(path, **options):
        if path == locked:
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES))
        return read(path, **options)

    monkeypatch.setattr(Path, "read_text", denied)
    answers(str(locked), str(key))
    assert questions.ask_public_key("Key:", required=True) == key
    assert f"lim cannot read {locked}" in capsys.readouterr().out


@pytest.mark.parametrize(
    "question",
    [
        lambda: choosers.choose_local_image(ImagePlan()),
        lambda: questions.ask_public_key("Key:", required=True),
    ],
    ids=["an image file", "a public key"],
)
def test_a_piped_name_too_long_is_not_shown(monkeypatch, capsys, question):
    command = cli.Command(lambda *_args, **_options: question(), "d", needs_root=False)
    monkeypatch.setitem(cli.COMMANDS, "single", command)
    monkeypatch.setattr("builtins.input", lambda: TOO_LONG)
    with pytest.raises(SystemExit):
        cli.main(["--type", "single", "--auto-confirm"])
    said = capsys.readouterr().out
    assert "lim cannot use the answer to its last question" in said
    assert TOO_LONG not in said
