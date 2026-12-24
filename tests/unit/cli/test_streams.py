import io
import os
import pty
import subprocess
import sys

import pytest

from lim.core import ui


def test_a_secret_lim_cannot_hide_is_announced():
    ask = "from lim.core import ui; assert ui.ask_secret('Secret:') == 'horse'"
    piped = subprocess.run(
        [sys.executable, "-c", ask],
        input="horse\n",
        text=True,
        capture_output=True,
        check=True,
        start_new_session=True,
    )
    assert piped.stderr == ""
    assert "[WARNING]" in piped.stdout
    assert "horse" not in piped.stdout


def test_a_secret_from_a_pipe_never_waits_for_the_terminal(monkeypatch):
    monkeypatch.setattr(ui.getpass, "getpass", lambda _prompt: pytest.fail("terminal"))
    monkeypatch.setattr(sys, "stdin", io.StringIO("horse\n"))
    assert ui.ask_secret("Secret:") == "horse"


LEAVES_THE_REST = """
import subprocess
from lim import cli
from lim.core import ui

def asks(*_arguments, **_options):
    ui.success(f"{ui.ask('Name:')} and {ui.ask_secret('Secret:')}")
    subprocess.run(["cat"], check=True)

cli.COMMANDS["guided"] = cli.Command(asks, "d", needs_root=False)
cli.main([])
"""


def test_what_lim_does_not_ask_for_reaches_the_program_it_starts():
    lim = subprocess.run(
        [sys.executable, "-c", LEAVES_THE_REST],
        input="pi\nhorse\npassphrase for ssh\n",
        text=True,
        capture_output=True,
        check=True,
    )
    assert lim.stdout.splitlines()[-2:] == ["[SUCCESS]: pi and horse", "passphrase for ssh"]


INSTALLS_BEFORE_THE_LAST_ANSWER = """
from types import SimpleNamespace
from lim import cli, packages
from lim.core import runner, ui
from lim.image import crossarch, raspberry

INSTALLS = {{"install", "upgrade", "-Sy", "-Syyu"}}

def asks(*_arguments, **_options):
    {install}
    ui.success(ui.ask_secret("Secret:"))

def stand_in(cmd, sudo):
    return ["cat"] if INSTALLS & {{*cmd}} else ["false" if "-V" in cmd else "true"]

runner._with_sudo = stand_in
crossarch.shutil.which = lambda tool: tool == "apt-get"
cli.COMMANDS["guided"] = cli.Command(asks, "d", needs_root=False)
cli.main([])
"""


@pytest.mark.parametrize(
    "install",
    [
        "crossarch.auto_enable('aarch64')",
        "packages.install_packages('arch', '/image', 'clevis')",
        "packages.install_packages('raspios', '/image', 'clevis')",
        "raspberry._update_system(SimpleNamespace(distribution='arch'), '/image')",
        "raspberry._update_system(SimpleNamespace(distribution='raspios'), '/image')",
    ],
)
def test_a_package_manager_does_not_get_the_answers_that_follow(install):
    lim = subprocess.run(
        [sys.executable, "-c", INSTALLS_BEFORE_THE_LAST_ANSWER.format(install=install)],
        input="horse\n",
        text=True,
        capture_output=True,
        check=True,
    )
    assert lim.stdout.splitlines()[-1] == "[SUCCESS]: horse"


def test_a_package_manager_keeps_the_terminal(monkeypatch):
    terminal, screen = pty.openpty()
    with os.fdopen(screen) as keyboard:
        monkeypatch.setattr(sys, "stdin", keyboard)
        assert ui.no_piped_answers() is None
    os.close(terminal)


@pytest.mark.parametrize("closed", ["<&-", ">&-", "2>&-", "<&- >&-", "<&- >&- 2>&-"])
def test_a_missing_stream_is_no_traceback(closed):
    script = "from lim import cli; cli.main(['--type', 'remote-unlock'])"
    lim = subprocess.run(
        ["sh", "-c", f'exec "$@" {closed}', "sh", sys.executable, "-c", script],
        input="",
        text=True,
        capture_output=True,
        check=False,
    )
    assert lim.returncode == 1
    assert "Traceback" not in lim.stderr
    assert ("[ERROR]" in lim.stdout) is (">&-" not in closed.split())


ASKS_TWICE = """
from lim import cli
from lim.core import ui

def asks(*_arguments, **_options):
    ui.success(ascii([ui.ask("Name:"), ui.ask_secret("Secret:")]))

cli.COMMANDS["guided"] = cli.Command(asks, "d", needs_root=False)
cli.main([])
"""


@pytest.mark.parametrize(
    ("piped", "answered"),
    [
        (b"pi\ngeheim\xa71234\nhorse\n", None),
        (b"pi\nK\xe4se-pass\nhorse\n", None),
        (b"p\xefi\nhorse\n", "['p\\udcefi', 'horse']"),
        (b"pi\nho\rrse\n", "['pi', 'ho\\rrse']"),
        (b"pi\r\nhorse\r\n", "['pi', 'horse']"),
        (b"pi\nK\xe4se-pass\n", None),
    ],
)
def test_an_entry_from_a_pipe_is_taken_whole_or_ends_lim(piped, answered):
    lim = subprocess.run(
        [sys.executable, "-c", ASKS_TWICE],
        input=piped,
        capture_output=True,
        check=False,
        env={**os.environ, "PYTHONIOENCODING": "utf-8:strict"},
        timeout=30,
    )
    last = lim.stdout.decode().splitlines()[-1]
    assert (last == f"[SUCCESS]: {answered}") is (answered is not None)
    assert lim.returncode == (0 if answered else 1)


def test_a_pipe_that_has_no_answer_yet_ends_without_a_traceback():
    reader, writer = os.pipe()
    os.set_blocking(reader, False)
    lim = subprocess.run(
        [sys.executable, "-c", ASKS_TWICE],
        stdin=reader,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    os.close(reader)
    os.close(writer)
    assert (lim.returncode, lim.stderr) == (1, "")


def test_a_new_secret_is_never_asked_visibly(monkeypatch):
    typed = ["", "horse", "house", "horse", "horse"]
    monkeypatch.setattr(ui, "ask", lambda prompt: pytest.fail(f"visible: {prompt}"))
    monkeypatch.setattr(ui, "_read_secret", lambda: typed.pop(0))
    monkeypatch.setattr(ui, "at_a_terminal", lambda: True)
    assert ui.ask_new_secret("New:", "Again:", required=True) == "horse"
    assert typed == []


@pytest.mark.parametrize("no_color", ["", "1"])
def test_no_color_turns_the_colours_off(no_color):
    terminal, screen = pty.openpty()
    subprocess.run(
        [sys.executable, "-c", "from lim.core import ui; ui.info('done')"],
        stdout=screen,
        check=True,
        env={**os.environ, "NO_COLOR": no_color},
    )
    said = os.read(terminal, 1000).decode()
    os.close(screen)
    os.close(terminal)
    assert "done" in said
    assert ("\033[" in said) is not bool(no_color)


@pytest.mark.parametrize("line_end", ["\n", " \n", "\r\n"])
def test_a_yes_to_a_plain_question_counts_whatever_ends_its_line(line_end):
    lim = subprocess.run(
        [sys.executable, "-c", "from lim.core import ui; print(ui.confirm('Sure?'))"],
        input=f"y{line_end}".encode(),
        capture_output=True,
        check=True,
    )
    assert lim.stdout.decode().splitlines()[-2:] == ["[QUESTION]: Sure? (y/N)", "True"]
