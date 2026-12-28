import contextlib
import os
import signal
import tempfile
from collections.abc import Iterator
from pathlib import Path

from tests.e2e.image import _blockdev


def mounts(device: str) -> list[str]:
    return _blockdev.value(["lsblk", "-nro", "MOUNTPOINT", device]).split()


def mappings(device: str) -> list[str]:
    listing = _blockdev.value(["lsblk", "-nro", "NAME,TYPE", device]).splitlines()
    return [line for line in listing if line.endswith(" crypt")]


def _processes(root: str) -> Iterator[int]:
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            with contextlib.suppress(OSError):
                if str((entry / "root").readlink()) == root:
                    yield int(entry.name)


def folders() -> list[str]:
    return [str(path) for path in Path(tempfile.gettempdir()).glob("linux-image-manager-*")]


@contextlib.contextmanager
def ended(device: str) -> Iterator[None]:
    try:
        yield
    finally:
        for pid in [pid for root in mounts(device) for pid in _processes(root)]:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
