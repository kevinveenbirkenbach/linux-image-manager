import builtins
import getpass
import subprocess
import sys
import time
import warnings

import pytest

from lim.core import ui

STOPPED_WHILE_ASKING = """
import contextlib
from lim.core import system, ui
with contextlib.suppress(KeyboardInterrupt), system.on_stop(system.interrupt):
    raise SystemExit(f"answered: {ui.ask_secret('Password:')!r}")
"""


def test_a_stop_without_a_terminal_ends_lim():
    with subprocess.Popen(
        [sys.executable, "-u", "-c", STOPPED_WHILE_ASKING],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        start_new_session=True,
    ) as process:
        assert any(b"Password:" in line for line in process.stdout)
        time.sleep(0.3)
        process.terminate()
        assert process.wait(timeout=5) == 0


def _cannot_turn_the_echo_off(_prompt: str) -> str:
    warnings.warn("echo stays on", getpass.GetPassWarning, stacklevel=1)
    return "read although it was shown"


@pytest.mark.parametrize("terminal", [False, True], ids=["a pipe", "a terminal that echoes"])
def test_lim_says_that_it_cannot_hide_before_it_reads_the_secret(monkeypatch, capsys, terminal):
    said_before_reading = []

    def read() -> str:
        said_before_reading.append(capsys.readouterr().out)
        return "open sesame"

    monkeypatch.setattr(ui, "at_a_terminal", lambda: terminal)
    monkeypatch.setattr(getpass, "getpass", _cannot_turn_the_echo_off)
    monkeypatch.setattr(builtins, "input", read)
    assert ui.ask_secret("Passphrase:") == "open sesame"
    [said] = said_before_reading
    assert "lim cannot hide what you type here." in said
    assert "open sesame" not in capsys.readouterr().out
