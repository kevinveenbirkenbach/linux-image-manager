import os
import re
import time
from pathlib import Path

import pytest

from tests.e2e._dialog import Step, run_lim

pytestmark = pytest.mark.e2e

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
REAP_SECONDS = 5


def _converse(script: str, steps: list[Step], timeout: float):
    return run_lim(
        [],
        main_path=FIXTURES / script,
        steps=steps,
        env={"PATH": os.environ["PATH"]},
        timeout=timeout,
    )


def _alive(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return False
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


def test_replies_reach_prompts_that_end_without_a_newline():
    outcome = _converse("prompter.py", [Step("/dev/", "loop7"), Step("Password: ", "phrase")], 10)
    assert outcome.returncode == 0, outcome.output
    assert "loop7:phrase" in outcome.output


def test_a_prompt_that_never_comes_fails_with_the_transcript():
    with pytest.raises(AssertionError, match="never printed 'Retype'"):
        _converse("prompter.py", [Step("Retype", "loop7")], 3)


def test_lim_exiting_before_a_prompt_fails_with_the_transcript():
    with pytest.raises(AssertionError, match="never printed 'Retype'"):
        _converse("__init__.py", [Step("Retype", "loop7")], 5)


def test_a_failed_conversation_also_kills_the_tools_lim_started():
    with pytest.raises(AssertionError) as failure:
        _converse("forker.py", [Step("Retype", "loop7")], 5)
    child = int(re.search(r"child (\d+)", str(failure.value)).group(1))
    deadline = time.monotonic() + REAP_SECONDS
    while _alive(child) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive(child)
