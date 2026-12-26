from tests.unit.cli.work.conftest import PASSPHRASE, PASSWORD

ERASES = ("wipefs", "fdisk", "dd", "mkfs.vfat", "mkfs.ext4")


def _erasing(commands: list) -> list:
    flat = [part for cmd in commands for part in (cmd if isinstance(cmd[0], list) else [cmd])]
    return [cmd for cmd in flat if cmd[0] in ERASES or "luksFormat" in cmd]


def test_new_secrets_are_read_hidden_until_both_entries_agree(dialogue, capsys):
    dialogue.run()
    said = "".join(capsys.readouterr())
    assert (dialogue.shown, dialogue.hidden) == ([], [])
    assert said.count("The two entries differ") == 2
    assert PASSPHRASE not in said
    assert PASSWORD not in said


def test_no_question_comes_after_the_last_one_and_the_work_is_done(dialogue, fake_runner):
    dialogue.run()
    assert dialogue.done == ["last_question"]
    assert fake_runner.find("luksFormat", "/dev/sda2")
    assert fake_runner.find("chpasswd")


def test_the_passphrase_is_asked_before_the_erase_and_goes_in_on_input_only(dialogue, fake_runner):
    dialogue.run()
    assert [_erasing(commands) for commands in dialogue.begun] == [[]] * 8
    assert _erasing(fake_runner.commands())
    opening = [
        text
        for kind, cmd, text in fake_runner.calls
        if kind == "run" and {"luksFormat", "luksOpen"} & {*cmd}
    ]
    assert len(opening) >= 2
    assert set(opening) == {f"{PASSPHRASE}\n"}
    assert not any(PASSPHRASE in str(command) for command in fake_runner.commands())
