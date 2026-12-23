import getpass
import os
import signal
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import FrameType

from lim.core import ui

STOP_SIGNALS = (signal.SIGHUP, signal.SIGINT, signal.SIGTERM)


def is_root() -> bool:
    return os.geteuid() == 0


def ensure_root() -> None:
    if is_root():
        return
    ui.info("Root privileges required. Re-executing with sudo...")
    script = str(Path(sys.argv[0]).resolve())
    os.execvp(  # noqa: S606  # nocheck: clean.tool-pragma -- sudo re-exec must replace the process
        "sudo", ["sudo", sys.executable, script, *sys.argv[1:]]
    )


def real_user() -> str:
    return os.environ.get("SUDO_USER") or getpass.getuser()


def real_home() -> Path:
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user:
        return Path("/home") / sudo_user
    return Path.home()


def interrupt(_number: int, _frame: FrameType | None) -> None:
    # Exception: a signal that arrives while an error is handled must not stop the rollback.
    if sys.exc_info()[0] is None:
        raise KeyboardInterrupt


@contextmanager
def on_stop(action: Callable[[int, FrameType | None], None] | signal.Handlers) -> Iterator[None]:
    replaced = {
        number: handler
        for number in STOP_SIGNALS
        if (handler := signal.getsignal(number)) != signal.SIG_IGN
    }
    try:
        for number in replaced:
            signal.signal(number, action)
        yield
    finally:
        for number, handler in replaced.items():
            # Exception: ignore_stops() holds until lim ends, so its handler stays in place.
            if signal.getsignal(number) == action:
                signal.signal(number, handler)


@contextmanager
def unstoppable() -> Iterator[None]:
    # Exception: a terminal signals every command too, and they inherit only an ignored signal.
    with on_stop(signal.SIG_IGN):
        yield


def ignore_stops() -> None:
    for number in STOP_SIGNALS:
        signal.signal(number, signal.SIG_IGN)


@contextmanager
def finish_first() -> Iterator[list[int]]:
    stops: list[int] = []
    with on_stop(lambda number, _frame: stops.append(number)):
        yield stops
    if stops:
        interrupt(stops[0], None)
