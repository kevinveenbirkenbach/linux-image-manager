import os
import signal
import subprocess
import sys

import pytest

from lim.core import runner, system
from lim.core.errors import LimError
from lim.storage.undo import undone_on_failure


def _fail(reason: str) -> None:
    raise LimError(reason)


def _run(steps, end) -> None:
    with undone_on_failure() as undo:
        for action, left in steps:
            undo.add(action, left)
        end()


def test_a_failed_run_is_undone_from_the_last_step_to_the_first(capsys):
    done = []
    steps = [(lambda: done.append("first"), "first"), (lambda: done.append("second"), "second")]
    with pytest.raises(LimError, match="broken"):
        _run(steps, lambda: _fail("broken"))
    assert done == ["second", "first"]
    assert "Everything this run changed is undone." in capsys.readouterr().out


def test_a_finished_run_is_not_undone():
    with undone_on_failure() as undo:
        undo.add(lambda: pytest.fail("undone"), "nothing")


def test_what_cannot_be_undone_is_named_and_the_rest_is_still_undone(capsys):
    done = []
    steps = [
        (lambda: done.append("folder"), "a folder"),
        (lambda: _fail("busy"), "an open drive"),
        (lambda: int("no number"), "a key slot"),
        (lambda: "an empty disk", "a disk"),
    ]
    with pytest.raises(LimError, match="broken"):
        _run(steps, lambda: _fail("broken"))
    said = capsys.readouterr().out
    assert done == ["folder"]
    assert "Left behind: an open drive (busy)" in said
    assert "Left behind: a key slot (invalid literal" in said
    assert "Left behind: an empty disk" in said
    assert "Everything" not in said


@pytest.mark.parametrize("register", ["add", "report"])
def test_only_a_run_that_takes_something_back_says_so(capsys, register):
    def fail_after_a_step() -> None:
        with undone_on_failure() as undo:
            getattr(undo, register)(lambda: "a disk with a part of the backup", "a disk")
            _fail("broken")

    with pytest.raises(LimError, match="broken"):
        fail_after_a_step()
    said = capsys.readouterr().out
    assert "Left behind: a disk with a part of the backup" in said
    assert ("Undoing" in said) is (register == "add")


def test_a_system_error_ends_as_a_lim_error():
    with pytest.raises(LimError, match="No space left"), undone_on_failure():
        raise OSError(28, "No space left on device")


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM])
def test_a_signal_undoes_the_run_and_a_second_one_does_not_stop_that(number):
    done = []

    def interrupted_step() -> None:
        os.kill(os.getpid(), number)
        done.append(signal.getsignal(number))

    before = signal.getsignal(number)
    with pytest.raises(KeyboardInterrupt):
        _run([(interrupted_step, "step")], lambda: os.kill(os.getpid(), number))
    assert done == [signal.SIG_IGN], "the commands of the undo would stop"
    assert signal.getsignal(number) == before


def test_a_run_under_nohup_survives_the_closed_terminal():
    before = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        with undone_on_failure():
            os.kill(os.getpid(), signal.SIGHUP)
    finally:
        signal.signal(signal.SIGHUP, before)


def test_two_signals_at_once_do_not_stop_the_undo():
    done = []

    def cancelled_twice() -> None:
        signal.pthread_sigmask(signal.SIG_BLOCK, system.STOP_SIGNALS)
        for number in system.STOP_SIGNALS:
            os.kill(os.getpid(), number)
        signal.pthread_sigmask(signal.SIG_UNBLOCK, system.STOP_SIGNALS)

    before = [signal.getsignal(number) for number in system.STOP_SIGNALS]
    with pytest.raises(KeyboardInterrupt):
        _run([(lambda: done.append("undone"), "step")], cancelled_twice)
    assert done == ["undone"]
    assert [signal.getsignal(number) for number in system.STOP_SIGNALS] == before


def test_a_signal_after_a_failure_does_not_stop_the_undo(monkeypatch):
    done = []
    unstoppable = system.unstoppable

    def signalled_just_before():
        os.kill(os.getpid(), signal.SIGTERM)
        return unstoppable()

    monkeypatch.setattr(system, "unstoppable", signalled_just_before)
    with pytest.raises(LimError, match="broken"):
        _run([(lambda: done.append("undone"), "step")], lambda: _fail("broken"))
    assert done == ["undone"]


def test_the_undo_starts_when_the_stopped_command_has_ended(tmp_path):
    made, seen = tmp_path / "made", []
    command = f'kill -TERM {os.getpid()}; sleep 0.3; touch "{made}"'
    with pytest.raises(KeyboardInterrupt):
        _run(
            [(lambda: seen.append(made.exists()), "a look")],
            lambda: runner.run(["sh", "-c", command]),
        )
    assert seen == [True]


UNDO_WITHOUT_A_READER = """
import os, signal, sys
from lim.core import runner
from lim.storage.undo import undone_on_failure

REMOVE = ["sh", "-c", 'echo "removing" >&2 && rm --verbose "$1"', "sh", sys.argv[1]]

def wait_until_the_reader_is_gone():
    print("waiting", flush=True)
    sys.stdin.read()

with undone_on_failure() as undo:
    if sys.argv[2] == "in its last step":
        undo.add(wait_until_the_reader_is_gone, "the wait")
    undo.add(lambda: runner.run(REMOVE) and None, "the file")
    if sys.argv[2] == "in its first step":
        undo.add(wait_until_the_reader_is_gone, "the wait")
    if sys.argv[2] == "before it":
        wait_until_the_reader_is_gone()
    os.kill(os.getpid(), signal.SIGINT)
"""


@pytest.mark.parametrize("when", ["before it", "in its first step", "in its last step"])
@pytest.mark.parametrize("errors", ["2>&2", "2>&-"])
def test_a_log_pipe_that_ends_first_does_not_stop_the_undo(tmp_path, when, errors):
    made = tmp_path / "made"
    made.touch()
    command = [sys.executable, "-c", UNDO_WITHOUT_A_READER, str(made), when]
    process = subprocess.Popen(
        ["sh", "-c", f'exec "$@" {errors}', "sh", *command],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    while "waiting" not in process.stdout.readline():
        assert process.poll() is None
    process.stdout.close()
    process.stdin.close()
    said = process.stderr.read()
    process.stderr.close()
    assert process.wait(30) != 0
    assert not made.exists()
    assert ("Everything this run changed is undone." in said) == (errors == "2>&2")
