import contextlib
import getpass
import os
import shutil
import signal
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import FrameType

from lim.core import ui
from lim.core.errors import LimError

STOP_SIGNALS = tuple(ui.STOPPED_BY)
SECURITY_MODULES = Path("/sys/kernel/security/lsm")


def is_root() -> bool:
    return os.geteuid() == 0


def ensure_root() -> None:
    if is_root():
        return
    if shutil.which("sudo") is None:
        raise LimError("This command needs root rights and sudo is missing: start lim as root.")
    ui.info("This command needs root rights; sudo may ask for your password now.")
    script = str(Path(sys.argv[0]).resolve())
    plain = ["env", "NO_COLOR=1"] if os.environ.get("NO_COLOR") else []
    os.execvp(  # noqa: S606  # nocheck: clean.tool-pragma -- sudo re-exec must replace the process
        "sudo", ["sudo", *plain, sys.executable, script, *sys.argv[1:]]
    )


def kernel_has_landlock() -> bool:
    return SECURITY_MODULES.is_file() and "landlock" in SECURITY_MODULES.read_text().split(",")


def processes_rooted_in(root: Path) -> list[int]:
    found = []
    for entry in Path("/proc").iterdir():
        with contextlib.suppress(OSError):
            if entry.name.isdigit() and (entry / "root").samefile(root):
                found.append(int(entry.name))
    return found


def require_tools(*names: str) -> None:
    missing = sorted(name for name in names if shutil.which(name) is None)
    if missing:
        raise LimError(
            f"This machine lacks: {', '.join(missing)}. Install what is missing, then start again."
        )


def real_user() -> str:
    return os.environ.get("SUDO_USER") or getpass.getuser()


def real_home() -> Path:
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user:
        return Path("/home") / sudo_user
    return Path.home()


def interrupt(number: int, _frame: FrameType | None) -> None:
    # Exception: a signal that arrives while an error is handled must not stop the rollback.
    if sys.exc_info()[0] is None:
        raise KeyboardInterrupt(number)


@contextlib.contextmanager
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


@contextlib.contextmanager
def unstoppable() -> Iterator[None]:
    # Exception: a terminal signals every command too, and they inherit only an ignored signal.
    with on_stop(signal.SIG_IGN):
        yield


def ignore_stops() -> None:
    for number in STOP_SIGNALS:
        signal.signal(number, signal.SIG_IGN)


@contextlib.contextmanager
def finish_first() -> Iterator[list[int]]:
    stops: list[int] = []
    with on_stop(lambda number, _frame: stops.append(number)):
        yield stops
    if stops:
        interrupt(stops[0], None)


def user_path(typed: str) -> Path:
    path = Path(typed)
    if path.parts[:1] == ("~",):
        path = Path(f"~{real_user()}", *path.parts[1:])
    with contextlib.suppress(RuntimeError):
        path = path.expanduser()
    return path.absolute()
