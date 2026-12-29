import contextlib
import errno
import os
import pwd
import signal
import subprocess
import sys
from collections.abc import Callable
from functools import partial
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lim.core import device, runner, system, ui, write_plan
from lim.core.errors import LimError
from lim.image import session
from lim.image.initramfs.update import register
from tests.e2e.storage.registry import _registry

E2E_MARKERS = ("e2e", "e2e_root", "e2e_fuse", "e2e_vm", "e2e_net", "e2e_docker")


def pytest_addoption(parser):
    parser.addoption(
        "--no-e2e-skips",
        action="store_true",
        help="Fail every selected end-to-end test that would be skipped (CI).",
    )
    parser.addoption(
        _registry.ALLOW_KEY_FILES,
        action="store_true",
        help="Run the storage tests although /etc/luks-keys holds key files of this computer.",
    )


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item):
    outcome = yield
    report = outcome.get_result()
    if not report.skipped or not item.config.getoption("--no-e2e-skips"):
        return
    if any(item.get_closest_marker(marker) for marker in E2E_MARKERS):
        report.outcome = "failed"
        report.longrepr = f"end-to-end test skipped where it must run: {report.longrepr}"


def _failure(cmd: list[str], error_msg: str | None) -> LimError:
    if error_msg is None:
        return LimError(f"Command failed: {' '.join(cmd)}")
    return LimError(error_msg)


class FakeRunner:
    def __init__(self):
        self.calls: list[tuple[str, list, str | None]] = []
        self.outputs: dict[str, str] = {}
        self.defaults: dict[str, str] = {}
        self.failures: set[str] = set()
        self.returncodes: dict[str, int] = {}
        self.success_by_fragment: dict[str, bool] = {}
        self.sudo_log: list[tuple[list[str], bool]] = []
        self.busy: set[str] = set()
        self.swapped: set[str] = set()
        self.held: list[str] = []
        self.required: list[str] = []

    def busy_reason(self, path: str) -> str:
        return os.strerror(errno.EBUSY) if path in self.busy else ""

    def disk_sequence(self, path: str) -> str:
        return "swapped" if path in self.swapped else "plugged"

    @contextlib.contextmanager
    def reserved(self, disk: device.PluggedDisk):
        device.refuse_changed(disk)
        self.calls.append(("hold", ["hold", disk.path], None))
        yield
        self.calls.append(("release", ["release", disk.path], None))

    def _fails(self, cmd: list[str]) -> bool:
        joined = " ".join(cmd)
        return any(fragment in joined for fragment in self.failures)

    def run(self, cmd, **options):
        cmd = [str(part) for part in cmd]
        self.calls.append(("run", cmd, options.get("input_text")))
        self.sudo_log.append((cmd, bool(options.get("sudo"))))
        joined = " ".join(cmd)
        codes = [code for fragment, code in self.returncodes.items() if fragment in joined]
        returncode = 1 if self._fails(cmd) else max(codes, default=0)
        if options.get("check") is not False and returncode != 0:
            raise _failure(cmd, options.get("error_msg"))
        return subprocess.CompletedProcess(cmd, returncode)

    def run_at_most(self, _seconds, cmd, *, sudo):
        self.run(cmd, sudo=sudo, check=False)

    def output(self, cmd, **_options):
        cmd = [str(part) for part in cmd]
        self.calls.append(("output", cmd, None))
        joined = " ".join(cmd)
        for mapping in (self.outputs, self.defaults):
            for fragment, value in mapping.items():
                if fragment in joined:
                    return value
        return ""

    def succeeds(self, cmd, *, sudo=False):
        cmd = [str(part) for part in cmd]
        self.sudo_log.append((cmd, sudo))
        self.calls.append(("succeeds", cmd, None))
        joined = " ".join(cmd)
        for fragment, value in self.success_by_fragment.items():
            if fragment in joined:
                return value
        return False

    def pipeline(self, *cmds, sudo_last=False, error_msg=None):
        cmds = [[str(part) for part in cmd] for cmd in cmds]
        self.sudo_log.append((cmds[-1], sudo_last))
        self.calls.append(("pipeline", cmds, None))
        for cmd in cmds:
            if self._fails(cmd):
                raise _failure(cmd, error_msg)

    def sync_disks(self):
        self.calls.append(("run", ["sync"], None))

    def commands(self) -> list[list[str]]:
        return [cmd for _, cmd, _ in self.calls]

    def chroot_steps(self) -> list[list[str]]:
        before = len(session.in_chroot("", []))
        return [cmd[before:] for cmd in self.commands() if cmd[0] == "chroot"]

    def find(self, *fragments: str) -> list[list[str]]:
        result = []
        for command in self.commands():
            joined = " ".join(
                " ".join(part) if isinstance(part, list) else part for part in command
            )
            if all(fragment in joined for fragment in fragments):
                result.append(command)
        return result


@pytest.fixture(autouse=True)
def no_disk_written_yet(monkeypatch):
    monkeypatch.setattr(device, "_unfinished", {})
    monkeypatch.setattr(device, "overwritten", set())


@pytest.fixture
def fake_runner(monkeypatch):
    fake = FakeRunner()
    monkeypatch.setattr(runner, "run", fake.run)
    monkeypatch.setattr(runner, "run_at_most", fake.run_at_most)
    monkeypatch.setattr(runner, "output", fake.output)
    monkeypatch.setattr(runner, "succeeds", fake.succeeds)
    monkeypatch.setattr(runner, "pipeline", fake.pipeline)
    monkeypatch.setattr(runner, "sync_disks", fake.sync_disks)
    monkeypatch.setattr(device, "busy_reason", fake.busy_reason)
    monkeypatch.setattr(device, "disk_sequence", fake.disk_sequence)
    monkeypatch.setattr(write_plan, "reserved", fake.reserved)
    monkeypatch.setattr(write_plan, "hold_name", fake.held.append)
    monkeypatch.setattr(system, "require_tools", lambda *names: fake.required.extend(names))
    return fake


def _end_the_questions(ended: list[str], tell: Callable, *told: object) -> None:
    ended.append(tell.__name__)
    tell(*told)


@pytest.fixture
def answers(monkeypatch):
    queue: list[str | Callable[[], str]] = []
    ended: list[str] = []

    def fake_ask(question: str) -> str:
        assert not ended, f"asked after the last question: {question}"
        assert queue, f"No scripted answer left for question: {question}"
        reply = queue.pop(0)
        return reply() if callable(reply) else reply

    monkeypatch.setattr(ui, "at_a_terminal", lambda: True)
    monkeypatch.setattr(ui, "ask", fake_ask)
    monkeypatch.setattr(ui, "ask_secret", fake_ask)
    for name in ("last_question", "last_question_but_the_passphrase"):
        monkeypatch.setattr(ui, name, partial(_end_the_questions, ended, getattr(ui, name)))

    def feed(*items: str | Callable[[], str]) -> None:
        ended.clear()
        queue.extend(items)

    feed.ended = ended
    return feed


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    owner = pwd.struct_passwd(("op", "x", os.getuid(), os.getgid(), "", str(home), "/bin/sh"))
    monkeypatch.setattr(system, "real_home", lambda: home)
    monkeypatch.setattr(system, "real_user", lambda: "op")
    monkeypatch.setattr(register.pwd, "getpwnam", {"op": owner}.__getitem__)
    return home


@pytest.fixture(autouse=True)
def own_stop_handlers():
    before = {number: signal.getsignal(number) for number in system.STOP_SIGNALS}
    yield
    for number, handler in before.items():
        signal.signal(number, handler)


@pytest.fixture
def quiet_signals():
    def quiet(_number, _frame):
        return None

    for number in system.STOP_SIGNALS:
        signal.signal(number, quiet)
    return quiet


@pytest.fixture
def planned(monkeypatch):
    calls: list[tuple] = []

    def confirm_plan(target: device.Device, effect: str) -> device.PluggedDisk:
        calls.append((target, effect))
        return device.PluggedDisk(target.name, "plugged")

    monkeypatch.setattr(write_plan, "confirm_plan", confirm_plan)
    return calls


@pytest.fixture
def no_plan(monkeypatch):
    monkeypatch.setattr(write_plan, "confirm_plan", lambda *_call: pytest.fail("plan"))
