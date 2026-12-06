import os
from pathlib import Path

import pytest

from tests.e2e.dialog import Step, run_lim

pytestmark = pytest.mark.e2e

PROMPTER = Path(__file__).resolve().parents[1] / "fixtures" / "prompter.py"


def _converse(steps: list[Step], timeout: float):
    return run_lim(
        [], main_path=PROMPTER, steps=steps, env={"PATH": os.environ["PATH"]}, timeout=timeout
    )


def test_replies_reach_prompts_that_end_without_a_newline():
    outcome = _converse([Step("/dev/", "loop7"), Step("Password: ", "phrase")], 10)
    assert outcome.returncode == 0, outcome.output
    assert "loop7:phrase" in outcome.output


def test_a_prompt_that_never_comes_fails_with_the_transcript():
    with pytest.raises(AssertionError, match="never printed 'Retype'"):
        _converse([Step("Retype", "loop7")], 1)
