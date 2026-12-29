import contextlib
import os
import shlex
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

from tests.e2e._dialog import Step, run_dialog
from tests.e2e.qemu import _config, _timing
from tests.e2e.qemu._config import QemuSpec
from tests.e2e.qemu.boot import _unlock

REQUIRED_TOOLS = [
    _config.qemu_binary("x86_64"),
    "debootstrap",
    "mkfs.ext4",
    "ssh",
    "ssh-keygen",
]
LIM = "env PYTHONUNBUFFERED=1 LANG=C.UTF-8 python3 /opt/lim/main.py --auto-confirm --type"
POWER_OFF_SECONDS = 300
_PAUSE = 5


@dataclass(frozen=True)
class Guest:
    spec: QemuSpec
    seconds: int

    def ask(self, command: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            _config.system_ssh_argv(self.spec, command),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=self.seconds,
        )

    def tell(self, *command: str) -> str:
        done = self.ask(shlex.join(command))
        assert done.returncode == 0, f"{command}:\n{done.stdout}{done.stderr}"
        return done.stdout.strip()

    def state(self) -> str:
        return self.ask("systemctl is-system-running --wait").stdout.strip()

    def lim(self, command: str, steps: list[Step]) -> None:
        outcome = run_dialog(
            _config.system_ssh_argv(self.spec, f"{LIM} {command}"),
            steps=steps,
            env={"PATH": os.environ["PATH"]},
            timeout=self.seconds,
        )
        assert outcome.returncode == 0, f"lim --type {command} failed:\n{outcome.output}"


def _await_login(guest: Guest, qemu: subprocess.Popen) -> None:
    deadline = time.monotonic() + guest.seconds
    while guest.ask("true").returncode != 0:
        _unlock.require_qemu_running(guest.spec, qemu)
        if time.monotonic() > deadline:
            raise RuntimeError(
                f"The guest took no login within {guest.seconds}s.\n"
                f"{_unlock.serial_tail(guest.spec, _unlock.SERIAL_TAIL_LINES_ON_TIMEOUT)}"
            )
        time.sleep(_PAUSE)


@contextlib.contextmanager
def started(spec: QemuSpec, disks: list[Path]) -> Iterator[Guest]:
    budget = _timing.boot_budget(spec.accel, "direct")
    guest = Guest(replace(spec, data_disks=tuple(disks)), budget.unlock_timeout)
    with _unlock.powered_on(guest.spec, budget) as qemu:
        _await_login(guest, qemu)
        yield guest
        guest.ask("systemctl poweroff")
        qemu.wait(timeout=POWER_OFF_SECONDS)
