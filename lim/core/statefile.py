import contextlib
import fcntl
import os
import pwd
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path

from lim.core.errors import LimError

_held = threading.local()


@contextlib.contextmanager
def as_owner(name: str, uid: int, gid: int) -> Iterator[None]:
    if os.geteuid() != 0 or uid == 0:
        yield
        return
    groups, egid = os.getgroups(), os.getegid()
    os.setgroups(os.getgrouplist(name, gid))
    try:
        os.setegid(gid)
        os.seteuid(uid)
        yield
    finally:
        os.seteuid(0)
        os.setegid(egid)
        os.setgroups(groups)


def _opened(lock_path: Path, uid: int, gid: int) -> int:
    lock_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory = os.open(lock_path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fchown(directory, uid, gid)
        descriptor = os.open(
            lock_path.name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=directory
        )
    finally:
        os.close(directory)
    try:
        os.fchown(descriptor, uid, gid)
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


@contextlib.contextmanager
def only_run(lock_path: Path, owner: pwd.struct_passwd, busy: str) -> Iterator[None]:
    with as_owner(owner.pw_name, owner.pw_uid, owner.pw_gid):
        descriptor = _opened(lock_path, owner.pw_uid, owner.pw_gid)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise LimError(busy) from None
        yield
    finally:
        os.close(descriptor)


@contextlib.contextmanager
def exclusive(lock_path: Path, uid: int, gid: int) -> Iterator[None]:
    held = _held.__dict__.setdefault("paths", set())
    if lock_path in held:
        yield
        return
    descriptor = _opened(lock_path, uid, gid)
    try:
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
    descriptor, temp = tempfile.mkstemp(dir=target.parent, prefix=".lim-")
    try:
        with os.fdopen(descriptor, "w") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        Path(temp).replace(target)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
    directory = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
