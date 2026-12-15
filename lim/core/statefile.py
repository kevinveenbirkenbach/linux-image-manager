import contextlib
import fcntl
import os
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path

_held = threading.local()


@contextlib.contextmanager
def exclusive(lock_path: Path, uid: int, gid: int) -> Iterator[None]:
    held = _held.__dict__.setdefault("paths", set())
    if lock_path in held:
        yield
        return
    lock_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        os.fchown(descriptor, uid, gid)
        os.chown(lock_path.parent, uid, gid)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        held.add(lock_path)
        try:
            yield
        finally:
            held.discard(lock_path)
    finally:
        os.close(descriptor)


def write_atomic(path: Path, text: str) -> None:
    target = path.resolve()
    descriptor, temp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
    try:
        with os.fdopen(descriptor, "w") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        Path(temp).replace(target)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
