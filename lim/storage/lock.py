import contextlib
import fcntl
import os
from collections.abc import Iterator
from pathlib import Path

from lim.core.errors import LimError

LOCK_PATH = Path("/run/lim-storage.lock")


@contextlib.contextmanager
def one_at_a_time() -> Iterator[None]:
    lock = os.open(LOCK_PATH, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise LimError(
                "Another lim is working on a disk. Finish that one, then start again."
            ) from None
        yield
    finally:
        os.close(lock)
