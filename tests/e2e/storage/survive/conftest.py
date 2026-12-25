import itertools
import os
import signal
from collections.abc import Callable
from functools import partial

import pytest

from lim.core import luks, runner, ui
from lim.core.errors import LimError
from tests.e2e.storage import blockdev

ASKS_PASSPHRASE = ("luksFormat", "luksAddKey", "luksOpen")
HASHES_PASSPHRASE = ("luksFormat", "luksAddKey")


STOPS_AT = ("run", "output", "succeeds")
NO_STORAGE_COMMAND_USES = ("run_at_most", "stream", "pipeline")


class Stopper:
    def __init__(self, *, fails: bool) -> None:
        self.real = {kind: getattr(runner, kind) for kind in STOPS_AT}
        self.fails = fails
        self.stop_at = 0
        self.seen: list[str] = []

    def _execute(self, kind: str, cmd: list[str], options: dict):
        if any(word in cmd for word in ASKS_PASSPHRASE) and "--key-file=" not in " ".join(cmd):
            options["input_text"] = f"{blockdev.THROWAWAY_LUKS_PHRASE}\n"
        if any(word in cmd for word in HASHES_PASSPHRASE):
            cmd = [*cmd, *blockdev.LUKS_FLAGS]
        return self.real[kind](cmd, **options)

    def step(self, kind: str, cmd: list[str], **options):
        cmd = [str(part) for part in cmd]
        nothing_changed_yet = not self.seen and kind != "run"
        if nothing_changed_yet:
            return self._execute(kind, cmd, options)
        position = len(self.seen)
        self.seen.append(" ".join(cmd))
        if position != self.stop_at:
            return self._execute(kind, cmd, options)
        if self.fails:
            raise LimError(f"stopped instead of: {self.seen[-1]}")
        result = self._execute(kind, cmd, options)
        os.kill(os.getpid(), signal.SIGINT)
        return result

    def every_stop(self, command: Callable[[], None], check: Callable[[str], None]) -> list[str]:
        for position in itertools.count():
            self.stop_at, self.seen = position, []
            try:
                command()
            except (KeyboardInterrupt, LimError):
                if len(self.seen) <= position:
                    raise
                check(self.seen[position])
            else:
                assert len(self.seen) == position, f"lim swallowed the stop at {self.seen}"
                return self.seen
        return []


@pytest.fixture(params=[False, True], ids=["cancelled-after", "failed-instead-of"])
def stopper(monkeypatch, request):
    stopper = Stopper(fails=request.param)
    for kind in STOPS_AT:
        monkeypatch.setattr(runner, kind, partial(stopper.step, kind))
    for kind in NO_STORAGE_COMMAND_USES:
        monkeypatch.setattr(runner, kind, lambda *cmd, **_o: pytest.fail(f"no stop at {cmd}"))
    return stopper


@pytest.fixture
def say(monkeypatch):
    def answer(*replies: str) -> None:
        queue = list(replies)
        monkeypatch.setattr(ui, "ask", lambda _question: queue.pop(0))
        monkeypatch.setattr(ui, "ask_secret", lambda _prompt: blockdev.THROWAWAY_LUKS_PHRASE)

    return answer


@pytest.fixture
def state():
    def read(drives: list[blockdev.Drive], luks_paths: list[str]) -> dict:
        registry = {
            path: (path.read_bytes(), path.stat().st_mode) if path.exists() else None
            for path in (luks.CRYPTTAB_PATH, luks.FSTAB_PATH)
        }
        keys = {path: path.read_bytes() for path in luks.LUKS_KEY_DIRECTORY.glob("*")}
        opened = {drive.device.name: blockdev.mappings(drive) for drive in drives}
        return {
            "registry": registry,
            "keys": keys,
            "key_folder": luks.LUKS_KEY_DIRECTORY.is_dir(),
            "slots": [blockdev.key_slots(path) for path in luks_paths],
            "opened": opened,
            "mounts": [blockdev.mounts_of(name) for names in opened.values() for name in names],
            "folders": sorted(blockdev.MEDIA.glob("encrypteddrive-*")),
        }

    return read


@pytest.fixture
def single(drives, tmp_path):
    def make(name: str) -> blockdev.Drive:
        drive = drives(blockdev.sparse(tmp_path / f"{name}.img", 320), partscan=True)
        blockdev.partition(drive)
        blockdev.luks_format(drive.partition_path)
        blockdev.fill([drive.partition_path], f"written on {name}\n", profile="single")
        return drive

    return make


@pytest.fixture
def pair(drives, tmp_path):
    members = [
        drives(blockdev.sparse(tmp_path / f"{name}.img", 320), partscan=False)
        for name in ("first", "second")
    ]
    paths = [member.device.path for member in members]
    for path in paths:
        blockdev.luks_format(path)
    blockdev.fill(paths, "mirrored\n", profile="raid1")
    return members
