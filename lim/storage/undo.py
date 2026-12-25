import contextlib
import signal
from collections.abc import Callable, Iterator

from lim.core import system, ui
from lim.core.errors import LimError

LeftBehind = str | None


class Undo:
    def __init__(self) -> None:
        self._steps: list[tuple[Callable[[], LeftBehind], str]] = []
        self._changes = False

    def add(self, action: Callable[[], LeftBehind], left_if_it_fails: str) -> None:
        self._steps.append((action, left_if_it_fails))
        self._changes = True

    def report(self, state: Callable[[], LeftBehind], unclear: str) -> None:
        self._steps.append((state, unclear))

    def keep_the_result(self) -> None:
        self._steps.clear()
        self._changes = False

    def takes_back(self) -> bool:
        return self._changes

    def run(self) -> list[str]:
        left = []
        for action, left_if_it_fails in reversed(self._steps):
            try:
                ui.replace_closed_output()
                rest = action()
            except (LimError, OSError, ValueError) as exc:
                rest = f"{left_if_it_fails} ({exc})"
            if rest:
                left.append(rest)
        ui.replace_closed_output()
        return left


@contextlib.contextmanager
def stop_waits() -> Iterator[None]:
    before = signal.pthread_sigmask(signal.SIG_BLOCK, system.STOP_SIGNALS)
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, before)


def _undo_and_tell(undo: Undo, failure: BaseException) -> None:
    ui.replace_closed_output()
    ui.failure(failure)
    if undo.takes_back():
        ui.info("Undoing what this run changed...")
    left = undo.run()
    for line in left:
        ui.warning(f"Left behind: {line}")
    if not left:
        ui.info("Everything this run changed is undone.")


@contextlib.contextmanager
def undone_on_failure() -> Iterator[Undo]:
    undo = Undo()
    with system.on_stop(system.interrupt):
        try:
            yield undo
        except OSError as problem:
            failure = LimError(str(problem))
            with system.unstoppable():
                _undo_and_tell(undo, failure)
            raise failure from problem
        except BaseException as failure:
            with system.unstoppable():
                _undo_and_tell(undo, failure)
            raise
