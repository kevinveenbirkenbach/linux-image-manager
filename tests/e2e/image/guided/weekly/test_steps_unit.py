import os

import pytest

from tests.e2e._dialog import Step, run_dialog
from tests.e2e.image.guided.weekly._steps import named_failure

UNPACKS = "[INFO]: Unpacking...\n  Running: tar\n"
INSTALLS = "[INFO]: Installing tor...\n  Running: pacman tor\n[INFO]: Content of x:\n"
CLEANS_UP = "[INFO]: Cleaning up...\n  Running: umount /mnt\n"
ENDS_GPG = "[INFO]: Ending the agent of pacman...\n  Running: gpgconf\n"


def _named(step: str, command: str, reason: str) -> str:
    return f"lim failed in the step {step!r}, its last command was {command!r}: {reason}"


@pytest.mark.parametrize(
    ("report", "step", "command", "reason"),
    [
        (
            f"{UNPACKS}{INSTALLS}{CLEANS_UP}[ERROR]: x\n",
            "Installing tor",
            "pacman tor",
            "x",
        ),
        (f"lim did not end in time:\n{UNPACKS}", "Unpacking", "tar", "lim did not end in time"),
        (
            f"{UNPACKS}{CLEANS_UP}{ENDS_GPG}[ERROR]: The work is done, but it is still mounted\n",
            "Cleaning up",
            "gpgconf",
            "The work is done, but it is still mounted",
        ),
        ("[QUESTION]: Login name\n[ERROR]: x\n", "Login name", "none", "x"),
        ("[ERROR]: No root rights\n", "none", "none", "No root rights"),
        (f"{UNPACKS}{CLEANS_UP}", "Unpacking", "tar", "it printed no error"),
    ],
    ids=[
        "a failed command",
        "no end in time",
        "a failed clean-up",
        "a question",
        "no step yet",
        "no error",
    ],
)
def test_the_step_before_the_clean_up_is_named(report, step, command, reason):
    assert named_failure(report) == _named(step, command, reason)


def test_a_build_without_an_end_still_tells_its_last_step():
    program = ["sh", "-c", "read -r _; echo '[INFO]: Installing tor...'; sleep 60"]
    with pytest.raises(AssertionError) as stopped:
        run_dialog(program, steps=[], env={"PATH": os.environ["PATH"]}, timeout=1)
    told = named_failure(str(stopped.value))
    assert told == _named("Installing tor", "none", "lim did not end in time")


def test_a_closed_input_still_tells_the_question():
    program = ["sh", "-c", "exec <&-; echo '[QUESTION]: Login name'; sleep 60"]
    steps = [Step("Login name", "secret answer")]
    with pytest.raises(AssertionError) as stopped:
        run_dialog(program, steps=steps, env={"PATH": os.environ["PATH"]}, timeout=30)
    told = named_failure(str(stopped.value))
    assert told == _named("Login name", "none", "lim did not read the answer to 'Login name'")


def test_an_answer_stays_out_of_the_text_of_its_step():
    assert "secret answer" not in repr(Step("Passphrase", "secret answer"))
