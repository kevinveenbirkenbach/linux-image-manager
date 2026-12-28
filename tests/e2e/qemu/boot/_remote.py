import contextlib
import subprocess
import time
from collections.abc import Iterator

import pytest

from lim.image.initramfs.update.remote_target import Connection
from tests.e2e.fixtures import remote_operator
from tests.e2e.fixtures.remote_operator import Operator
from tests.e2e.qemu import _harness, _timing
from tests.e2e.qemu._config import QemuSpec
from tests.e2e.qemu._harness import HarnessConfig
from tests.e2e.qemu.boot import _endpoint
from tests.e2e.qemu.boot import _unlock as boot_unlock

GUEST_NAME = "lim-e2e"
SYSTEM_ONION_KEY = "SYSTEM_ONION_ADDRESS"
SYSTEM_SSH_TIMEOUT = 900
ATTEMPT_PAUSE = 15
REBOOT_TIMEOUT = 300


@contextlib.contextmanager
def running(cfg: HarnessConfig, spec: QemuSpec) -> Iterator[subprocess.Popen]:
    budget = _timing.boot_budget(spec.accel, cfg.unlock_transport)
    with boot_unlock.running(spec, budget) as qemu:
        yield qemu


def system_onion(cfg: HarnessConfig) -> str:
    return boot_unlock.parse_env_file(cfg.work_dir / _harness.IMAGE_ENV_NAME)[SYSTEM_ONION_KEY]


def operator_target(cfg: HarnessConfig, spec: QemuSpec, op: Operator) -> Connection:
    record = {
        "target": spec.onion_address,
        "key": str(spec.ssh_key_path),
        "unlock_command": spec.unlock_command,
        "luks_uuid": spec.luks_uuid,
        "hostname": GUEST_NAME,
    }
    remote_operator.save_record(op, GUEST_NAME, record)
    remote_operator.pin_system(op, GUEST_NAME, cfg.work_dir / "rootfs")
    return remote_operator.connection(op, GUEST_NAME, system_onion(cfg), cfg.system_ssh_user)


def route_over_tor(monkeypatch: pytest.MonkeyPatch, spec: QemuSpec) -> list[str]:
    monkeypatch.setenv("TORSOCKS_TOR_PORT", str(spec.socks_port))
    options = remote_operator.login_options(spec.ssh_key_path)
    remote_operator.route_ssh(monkeypatch, options)
    return options


def _answered(target: Connection, options: list[str]) -> str | None:
    try:
        done = remote_operator.target_run(target, options, ["true"])
    except subprocess.TimeoutExpired:
        return "the SSH attempt timed out"
    return None if done.returncode == 0 else done.stderr.strip()


def await_system_ssh(
    spec: QemuSpec, target: Connection, options: list[str], qemu: subprocess.Popen
) -> None:
    print(f"\n[harness] waiting for the running system at {target.address} ...", flush=True)
    deadline = time.monotonic() + SYSTEM_SSH_TIMEOUT
    failure = "no attempt finished"
    while time.monotonic() < deadline:
        if qemu.poll() is not None:
            raise RuntimeError(f"QEMU exited (code {qemu.returncode}) before SSH answered.")
        if spec.tor_control is not None:
            _endpoint.forget_failed_lookups(spec.tor_control)
        failure = _answered(target, options)
        if failure is None:
            return
        time.sleep(ATTEMPT_PAUSE)
    raise RuntimeError(
        f"The running system never answered SSH at {target.address} within "
        f"{SYSTEM_SSH_TIMEOUT}s: {failure}"
    )


def await_reboot(qemu: subprocess.Popen) -> None:
    print("\n[harness] waiting for the guest reboot to end QEMU (-no-reboot) ...", flush=True)
    code = qemu.wait(timeout=REBOOT_TIMEOUT)
    if code != 0:
        raise RuntimeError(f"QEMU ended with code {code} instead of a clean guest reboot.")
