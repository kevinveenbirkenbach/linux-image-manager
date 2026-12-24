import contextlib
import os
import pty
import subprocess
import sys
import termios
import time

STOPPED_WHILE_ASKING = """
import contextlib
from lim.core import system, ui
with contextlib.suppress(KeyboardInterrupt), system.on_stop(system.interrupt):
    raise SystemExit(f"answered: {ui.ask_secret('Password:')!r}")
"""
ASKING_AT_THE_TERMINAL = """
import os, sys
from lim.core import ui
os.open(sys.argv[1], os.O_RDWR)
print(ui.ask_secret("Password:"))
"""


@contextlib.contextmanager
def _asking(script, *arguments):
    with subprocess.Popen(
        [sys.executable, "-u", "-c", script, *arguments],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        start_new_session=True,
    ) as process:
        try:
            assert b"Password:" in process.stdout.readline()
            yield process
        finally:
            process.kill()


def _wait_until_nothing_is_shown(terminal):
    for _ in range(500):
        if not termios.tcgetattr(terminal)[3] & termios.ECHO:
            return
        time.sleep(0.01)


def test_a_stop_without_a_terminal_ends_lim():
    with _asking(STOPPED_WHILE_ASKING) as process:
        time.sleep(0.3)
        process.terminate()
        assert process.wait(timeout=5) == 0


def test_without_a_terminal_the_password_comes_from_the_pipe():
    with _asking("from lim.core import ui; print(ui.ask_secret('Password:'))") as process:
        assert process.communicate(b"piped\n", timeout=5)[0] == b"piped\n"


def test_piped_answers_do_not_replace_the_password_typed_at_the_terminal():
    keyboard, terminal = pty.openpty()
    try:
        with _asking(ASKING_AT_THE_TERMINAL, os.ttyname(terminal)) as process:
            process.stdin.write(b"the next answer\n")
            process.stdin.flush()
            _wait_until_nothing_is_shown(terminal)
            os.write(keyboard, b"typed\n")
            assert process.communicate(timeout=5)[0].strip() == b"typed"
    finally:
        os.close(keyboard)
        os.close(terminal)
