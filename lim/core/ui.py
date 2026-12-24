import contextlib
import fcntl
import getpass
import io
import os
import select
import signal
import sys
import warnings
from collections.abc import Callable, Iterator

from lim.core.errors import LimError

STDIN, STDOUT, STDERR = 0, 1, 2
CTRL_C = "Stopped by Ctrl+C."
YES, NO = ("y", "yes"), ("", "n", "no")
STOPPED_BY = {
    signal.SIGHUP: "Stopped by the signal SIGHUP, which a closed terminal or a lost connection "
    "sends.",
    signal.SIGINT: CTRL_C,
    signal.SIGTERM: "Stopped by the signal SIGTERM, which asks a program to end.",
}
NOT_FROM_A_PIPE = (
    "lim cannot use the answer to its last question. The answers come from a pipe, so lim "
    "neither shows this one nor takes the next line in its place: either can be a password."
)
_told: list[BaseException] = []

_USE_COLOR = os.isatty(STDOUT) and not os.environ.get("NO_COLOR")


def _color(code: str) -> str:
    return f"\033[{code}m" if _USE_COLOR else ""


COLOR_RED = _color("31")
COLOR_GREEN = _color("32")
COLOR_YELLOW = _color("33")
COLOR_BLUE = _color("34")
COLOR_MAGENTA = _color("35")
COLOR_CYAN = _color("36")
COLOR_WHITE = _color("37")
COLOR_DIM = _color("2")
COLOR_RESET = _color("0")


class _OneByteAtATime(io.FileIO):
    def read1(self, _size: int) -> bytes:
        return self.read(1) or b""


def _open_missing_streams() -> None:
    while (null := os.open(os.devnull, os.O_RDWR)) <= STDERR:
        fcntl.fcntl(null, fcntl.F_SETFD, 0)
    os.close(null)
    sys.stdin = sys.stdin or os.fdopen(STDIN, closefd=False)
    sys.stdout = sys.stdout or os.fdopen(STDOUT, "w", closefd=False)
    sys.stderr = sys.stderr or os.fdopen(STDERR, "w", closefd=False)


def share_the_streams() -> None:
    given = sys.stdin is sys.__stdin__
    _open_missing_streams()
    if given and not sys.stdin.isatty():
        shared = _OneByteAtATime(STDIN, closefd=False)
        sys.stdin = io.TextIOWrapper(
            shared, encoding=sys.stdin.encoding, errors="surrogateescape", newline="\n"
        )


def _is_closed(descriptor: int) -> bool:
    poll = select.poll()
    poll.register(descriptor, 0)
    return bool(poll.poll(0))


def replace_closed_output() -> None:
    if _is_closed(STDERR):
        null = os.open(os.devnull, os.O_RDWR)
        if null == STDERR:
            fcntl.fcntl(STDERR, fcntl.F_SETFD, 0)
        else:
            os.dup2(null, STDERR)
            os.close(null)
    if _is_closed(STDOUT):
        os.dup2(STDERR, STDOUT)


@contextlib.contextmanager
def _open_output() -> Iterator[None]:
    try:
        yield
    except OSError:
        replace_closed_output()
        with contextlib.suppress(OSError):
            sys.stdout.flush()


def say(line: str) -> None:
    with _open_output():
        print(line)


def pass_on(output: bytes) -> None:
    with _open_output():
        sys.stdout.buffer.write(output)
        sys.stdout.buffer.flush()


def message(color: str, tag: str, text: str) -> None:
    say(f"{color}[{tag}]:{COLOR_RESET} {text}")


def command(text: str) -> None:
    say(f"{COLOR_DIM}  Running: {text}{COLOR_RESET}")


def question(text: str) -> None:
    say("")
    message(COLOR_MAGENTA, "QUESTION", text)


def info(text: str) -> None:
    message(COLOR_BLUE, "INFO", text)


def warning(text: str) -> None:
    message(COLOR_YELLOW, "WARNING", text)


def success(text: str) -> None:
    message(COLOR_GREEN, "SUCCESS", text)


def error(text: str) -> None:
    message(COLOR_RED, "ERROR", text)


def explanation(problem: BaseException) -> str:
    if isinstance(problem, KeyboardInterrupt):
        return STOPPED_BY[problem.args[0]] if problem.args else CTRL_C
    if isinstance(problem, EOFError):
        return "The input ended while lim waited for an answer."
    return str(problem)


def failure(problem: BaseException) -> bool:
    if any(told is problem for told in _told):
        return False
    _told.append(problem)
    say("")
    error(explanation(problem))
    return True


def at_a_terminal() -> bool:
    return sys.stdin.isatty()


def no_piped_answers() -> str | None:
    return None if at_a_terminal() else ""


def ask_again(reason: str) -> None:
    if not at_a_terminal():
        raise LimError(NOT_FROM_A_PIPE)
    warning(reason)


def _ask_until_readable(prompt: str, read: Callable[[], str], errors: str) -> str:
    while True:
        question(prompt)
        with contextlib.suppress(UnicodeError):
            answer = read()
            answer.encode(errors=errors)
            return answer
        ask_again(
            "lim cannot read a character of this entry. Type it again, or choose another one."
        )


def ask(prompt: str) -> str:
    return _ask_until_readable(prompt, input, "surrogateescape").strip()


def _read_secret() -> str:
    if at_a_terminal():
        with contextlib.suppress(getpass.GetPassWarning), warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            return getpass.getpass("(nothing appears while you type) ")
    warning("lim cannot hide what you type here.")
    return input().removesuffix("\r")


def ask_secret(prompt: str) -> str:
    return _ask_until_readable(prompt, _read_secret, "strict")


def ask_new_secret(prompt: str, repeat_prompt: str, *, required: bool) -> str:
    while True:
        secret = ask_secret(prompt)
        if not secret and required:
            ask_again("It must not be empty.")
        elif not secret or ask_secret(repeat_prompt) == secret:
            return secret
        else:
            ask_again("The two entries differ; type both again.")


def last_question() -> None:
    success("That was the last question. lim works alone from here; this can take a while.")


def last_question_but_the_passphrase(path: str, askers: list[str]) -> None:
    success(
        f"That was the last question of lim. Stay near: the passphrase of {path} can still be "
        f"asked for, {' and '.join(askers)}."
    )


def confirm(prompt: str) -> bool:
    while True:
        answer = ask(f"{prompt} (y/N)").lower()
        if answer in NO:
            return False
        if answer in YES:
            return True
        ask_again("Answer y or n; Enter alone means n.")


def header() -> None:
    say(
        f"\n{COLOR_YELLOW}LINUX IMAGE MANAGER (lim)\n"
        "An administration tool designed by and for Kevin Veen-Birkenbach.\n"
        "Licensed under the GNU General Public License, version 3."
        f"{COLOR_RESET}\n"
    )
