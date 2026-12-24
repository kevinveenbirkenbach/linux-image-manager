import contextlib
import fcntl
import os
import select
from collections.abc import Callable, Iterator

from lim.core import system, ui
from lim.core.errors import LimError

STDOUT, STDERR = 1, 2
LeftBehind = str | None


def _is_closed(descriptor: int) -> bool:
    poll = select.poll()
    poll.register(descriptor, 0)
    return bool(poll.poll(0))


def _replace_closed_output() -> None:
    if _is_closed(STDERR):
        null = os.open(os.devnull, os.O_RDWR)
        if null == STDERR:
            fcntl.fcntl(STDERR, fcntl.F_SETFD, 0)
        else:
            os.dup2(null, STDERR)
            os.close(null)
    if _is_closed(STDOUT):
        os.dup2(STDERR, STDOUT)


class Undo:
    def __init__(self) -> None:
        self._steps: list[tuple[Callable[[], LeftBehind], str]] = []

    def add(self, action: Callable[[], LeftBehind], left_if_it_fails: str) -> None:
        self._steps.append((action, left_if_it_fails))

    def keep_the_result(self) -> None:
        self._steps.clear()

    def run(self) -> list[str]:
        left = []
        for action, left_if_it_fails in reversed(self._steps):
            try:
                _replace_closed_output()
                rest = action()
            except (LimError, OSError, ValueError) as exc:
                rest = f"{left_if_it_fails} ({exc})"
            if rest:
                left.append(rest)
        _replace_closed_output()
        return left


@contextlib.contextmanager
def undone_on_failure() -> Iterator[Undo]:
    undo = Undo()
    with system.on_stop(system.interrupt):
        try:
            yield undo
        except BaseException as failure:
            with system.unstoppable():
                left = undo.run()
            for line in left:
                ui.warning(f"Left behind: {line}")
            if not left:
                ui.info("Everything this run changed is undone.")
            if isinstance(failure, OSError):
                raise LimError(str(failure)) from failure
            raise
