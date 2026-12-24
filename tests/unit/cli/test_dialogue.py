import io
import os
import signal
import subprocess
import sys

import pytest

from lim import cli
from lim.core import device, system, ui
from lim.core.device import PluggedDisk
from lim.core.errors import LimError
from lim.image import backup
from lim.storage.undo import undone_on_failure


@pytest.fixture
def typed(monkeypatch):
    def feed(*lines: str) -> None:
        text = "".join(f"{line}\n" for line in lines)
        monkeypatch.setattr(sys, "stdin", io.StringIO(text))
        monkeypatch.setattr(ui, "at_a_terminal", lambda: True)

    return feed


def _run(monkeypatch, name, action):
    command = cli.Command(lambda *_args, **_options: action(), "d", needs_root=False)
    monkeypatch.setitem(cli.COMMANDS, name, command)
    with pytest.raises(SystemExit) as stopped:
        cli.main(["--type", name, "--auto-confirm"])
    return stopped.value.code


@pytest.mark.parametrize(
    ("reply", "expected"),
    [("y", True), ("Y", True), ("yes", True), ("", False), ("n", False), ("No", False)],
)
def test_a_yes_or_no_question_takes_every_usual_spelling(typed, reply, expected):
    typed(reply)
    assert ui.confirm("Sure?") is expected


def test_an_unclear_answer_never_counts_as_a_no(typed):
    typed("ja", "maybe", "y")
    assert ui.confirm("Encrypt?") is True


@pytest.mark.usefixtures("fake_runner")
@pytest.mark.parametrize("unknown", ["nope", "", "null"])
def test_an_unknown_disk_is_asked_again(answers, monkeypatch, unknown):
    answers(unknown, "sda")
    monkeypatch.setattr(device, "is_block_device", lambda path: path == "/dev/sda")
    assert device.select_device() == device.Device("sda")


def test_a_new_secret_is_asked_until_both_entries_agree(answers):
    answers("", "one", "two", "both", "both")
    assert ui.ask_new_secret("New:", "Repeat:", required=True) == "both"


def test_a_secret_that_may_be_skipped_is_not_asked_twice(answers):
    answers("")
    assert ui.ask_new_secret("New:", "Repeat:", required=False) == ""


@pytest.mark.parametrize(
    "problem", [EOFError(), KeyboardInterrupt(), OSError("no"), ValueError("a")]
)
def test_no_failure_ends_in_a_traceback(monkeypatch, capsys, problem):
    def fail() -> None:
        raise problem

    assert _run(monkeypatch, "lock", fail) == 1
    assert "[ERROR]" in capsys.readouterr().out


def test_a_second_ctrl_c_does_not_cut_the_report_off(monkeypatch, capsys):
    say = ui.say
    signal.signal(signal.SIGINT, signal.default_int_handler)

    def interrupted_say(line: str) -> None:
        os.kill(os.getpid(), signal.SIGINT)
        say(line)

    def fail() -> None:
        monkeypatch.setattr(ui, "say", interrupted_say)
        raise KeyboardInterrupt

    assert _run(monkeypatch, "guided", fail) == 1
    assert "No disk was changed" in capsys.readouterr().out
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler


@pytest.mark.parametrize("name", cli.ERASES_DISKS)
def test_a_failure_before_the_first_write_says_so(monkeypatch, capsys, name):
    def fail() -> None:
        raise LimError("the download failed")

    assert _run(monkeypatch, name, fail) == 1
    assert "No disk was changed" in capsys.readouterr().out


@pytest.mark.usefixtures("fake_runner")
def test_a_failure_after_the_first_write_names_the_disk(monkeypatch, capsys):
    def fail() -> None:
        device.start_writing(PluggedDisk("sda", "plugged"), device.ERASED)
        raise KeyboardInterrupt

    assert _run(monkeypatch, "guided", fail) == 1
    output = capsys.readouterr().out
    assert f"/dev/sda {device.ERASED}" in output
    assert "No disk was changed" not in output
    assert not output.rstrip().endswith(device.ERASED)


def test_a_complete_restore_is_not_told_to_start_again(monkeypatch, capsys):
    def stopped_at_the_end() -> None:
        device.mark(device.Device("sda"), backup.RESTORED)
        raise KeyboardInterrupt

    assert _run(monkeypatch, "restore", stopped_at_the_end) == 1
    output = capsys.readouterr().out
    assert f"/dev/sda {backup.RESTORED}" in output
    assert output.rstrip().endswith(backup.RESTORED)


def test_a_swapped_disk_does_not_count_as_written(fake_runner):
    fake_runner.swapped.add("/dev/sda")
    with pytest.raises(LimError):
        device.start_writing(PluggedDisk("sda", "plugged"), device.ERASED)
    assert device.unfinished() == {}


def _with_a_reader_that_stops(script: str, errors: str) -> tuple[int, str]:
    lim = subprocess.Popen(
        ["sh", "-c", f'exec "$@" {errors}', "sh", sys.executable, "-c", script],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    lim.stdout.close()
    _, terminal = lim.communicate("the reader is gone\n", timeout=30)
    return lim.returncode, terminal


def test_a_reader_that_stops_early_gets_no_traceback():
    script = "import sys; from lim import cli; input(); cli.main(['--type', 'profiles'])"
    assert _with_a_reader_that_stops(script, "2>&2") == (1, "")


STOPPED_TOGETHER_WITH_THE_READER = """
import sys
from lim import cli
from lim.core import ui

def stopped(*_arguments, **_options):
    try:
        input()
        raise KeyboardInterrupt
    finally:
        ui.info("Cleaning up...")
        open(sys.argv[1], "w").close()

cli.COMMANDS["guided"] = cli.Command(stopped, "d", needs_root=False)
sys.argv.append({cleaned!r})
cli.main(["--auto-confirm"])
"""


@pytest.mark.parametrize("terminal_is_open", [True, False])
def test_a_pipe_that_closes_stops_no_clean_up_and_hides_no_failure(tmp_path, terminal_is_open):
    cleaned = tmp_path / "cleaned"
    script = STOPPED_TOGETHER_WITH_THE_READER.format(cleaned=str(cleaned))
    code, terminal = _with_a_reader_that_stops(script, "2>&2" if terminal_is_open else "2>&1")
    assert code == 1
    assert cleaned.exists()
    assert ("No disk was changed" in terminal) is terminal_is_open


SENTENCES = [ui.STOPPED_BY[number] for number in system.STOP_SIGNALS]


@pytest.mark.usefixtures("quiet_signals")
@pytest.mark.parametrize("number", system.STOP_SIGNALS)
def test_every_stop_cleans_up_and_is_named_by_its_own_signal(monkeypatch, capsys, number):
    cleaned = []

    def stopped() -> None:
        try:
            os.kill(os.getpid(), number)
        finally:
            cleaned.append(number)

    assert _run(monkeypatch, "guided", stopped) == 1
    assert cleaned == [number]
    said = capsys.readouterr().out
    assert [said.count(sentence) for sentence in SENTENCES] == [
        int(number == other) for other in system.STOP_SIGNALS
    ]
    assert len(set(SENTENCES)) == len(SENTENCES)


def test_a_failure_the_undo_has_told_is_not_told_again(monkeypatch, capsys):
    def fail() -> None:
        with undone_on_failure() as undo:
            undo.add(lambda: ui.info("one step back"), "a step")
            raise OSError("the stick is full")

    assert _run(monkeypatch, "single", fail) == 1
    said = capsys.readouterr().out
    assert said.count("the stick is full") == 1
    assert said.index("the stick is full") < said.index("one step back")
    assert "No disk was changed" not in said


def test_guided_asks_for_its_start_once(monkeypatch):
    started = []
    guided = cli.Command(lambda *_args, **_options: started.append(True), "d", needs_root=False)
    monkeypatch.setitem(cli.COMMANDS, "guided", guided)
    monkeypatch.setattr("builtins.input", lambda *_args: pytest.fail("a second start question"))
    cli.main(["--type", "guided"])
    assert started == [True]


def test_no_color_reaches_lim_through_sudo(monkeypatch):
    started = []
    monkeypatch.setattr(system, "is_root", lambda: False)
    monkeypatch.setattr(system.shutil, "which", lambda name: name)
    monkeypatch.setattr(os, "execvp", lambda _file, argv: started.append(argv))
    monkeypatch.setenv("NO_COLOR", "1")
    system.ensure_root()
    monkeypatch.delenv("NO_COLOR")
    system.ensure_root()
    coloured, plain = started[1], started[0]
    assert plain == ["sudo", "env", "NO_COLOR=1", *coloured[1:]]


def test_a_machine_without_sudo_is_told_to_start_lim_as_root(monkeypatch):
    monkeypatch.setattr(system, "is_root", lambda: False)
    monkeypatch.setattr(system.shutil, "which", lambda _name: None)
    with pytest.raises(LimError, match="as root"):
        system.ensure_root()
