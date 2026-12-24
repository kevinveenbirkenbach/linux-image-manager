import subprocess
import sys
import time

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
