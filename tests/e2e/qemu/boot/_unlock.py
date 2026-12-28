import contextlib
import subprocess
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

from tests.e2e.qemu import _config
from tests.e2e.qemu._config import QemuSpec
from tests.e2e.qemu._timing import BootBudget
from tests.e2e.qemu.boot import _endpoint
from tests.e2e.qemu.boot._delivery import Delivery, ssh_log_path

DELIVERY_INTERVAL = 8
RETIRED_WATCH = 60
_POLL_INTERVAL = 2
_SERIAL_TAIL_LINES = 15
_SERIAL_TAIL_LINES_ON_TIMEOUT = 45
_QEMU_STDERR_TAIL_LINES = 10
_SSH_LOG_TAIL_LINES = 15
_CLIENT_TOR_TAIL_LINES = 20


def _serial_contains(spec: QemuSpec, needle: str) -> bool:
    log = spec.serial_log
    return log.is_file() and needle in log.read_text(errors="replace")


def _stream_new_serial(spec: QemuSpec, offset: int) -> int:
    log = spec.serial_log
    if not log.is_file():
        return offset
    data = log.read_bytes()
    if len(data) > offset:
        print(data[offset:].decode(errors="replace"), end="", flush=True)
    return len(data)


def _serial_tail(spec: QemuSpec, lines: int) -> str:
    if not spec.serial_log.is_file():
        return "(no serial output captured)"
    tail = spec.serial_log.read_text(errors="replace").splitlines()[-lines:]
    return "serial tail:\n  " + "\n  ".join(tail)


def _qemu_stderr_path(spec: QemuSpec) -> Path:
    return spec.work_dir / "qemu.stderr.log"


def _qemu_stderr_tail(spec: QemuSpec) -> str:
    path = _qemu_stderr_path(spec)
    if not path.is_file() or not path.read_text(errors="replace").strip():
        return ""
    tail = path.read_text(errors="replace").splitlines()[-_QEMU_STDERR_TAIL_LINES:]
    return "\nqemu stderr:\n  " + "\n  ".join(tail)


def _ssh_log_tail(spec: QemuSpec) -> str:
    path = ssh_log_path(spec)
    if not path.is_file() or not path.read_text(errors="replace").strip():
        return ""
    tail = path.read_text(errors="replace").splitlines()[-_SSH_LOG_TAIL_LINES:]
    return "\nssh delivery log:\n  " + "\n  ".join(tail)


def _client_tor_tail(spec: QemuSpec) -> str:
    path = spec.work_dir / "tor-client-hs.log"
    if not path.is_file() or not path.read_text(errors="replace").strip():
        return ""
    lines_out = [
        line
        for line in path.read_text(errors="replace").splitlines()
        if any(k in line.lower() for k in ("desc", "rend", "intro", "hs_", "onion"))
    ][-_CLIENT_TOR_TAIL_LINES:]
    return "\nclient tor HS log:\n  " + "\n  ".join(lines_out)


def _unlock_target(spec: QemuSpec) -> str:
    if spec.direct_ssh_port:
        return f"127.0.0.1:{spec.direct_ssh_port} -> guest dropbear (direct)"
    return f"{spec.onion_address}:22 (Tor onion)"


def _stop_qemu(qemu: subprocess.Popen) -> None:
    qemu.terminate()
    try:
        qemu.wait(timeout=15)
    except subprocess.TimeoutExpired:
        qemu.kill()
        qemu.wait(timeout=10)


def _require_qemu_running(spec: QemuSpec, qemu: subprocess.Popen) -> None:
    if qemu.poll() is not None:
        raise RuntimeError(
            f"QEMU exited early (code {qemu.returncode}).\n"
            f"{_serial_tail(spec, _SERIAL_TAIL_LINES)}{_qemu_stderr_tail(spec)}"
        )


def _schedule_delivery(
    spec: QemuSpec,
    budget: BootBudget,
    delivery: Delivery | None,
    next_delivery: float,
) -> tuple[Delivery | None, float]:
    idle = delivery is None or not delivery.is_alive()
    if not idle or time.monotonic() < next_delivery:
        return delivery, next_delivery
    if spec.tor_control is not None:
        _endpoint.forget_failed_lookups(spec.tor_control)
    print("\n[harness] delivering passphrase (holding session open) ...", flush=True)
    delivery = Delivery(spec, budget.ssh_attempt_timeout)
    return delivery, time.monotonic() + DELIVERY_INTERVAL


def _await_boot_ok(spec: QemuSpec, qemu: subprocess.Popen, budget: BootBudget) -> None:
    deadline = time.monotonic() + budget.unlock_timeout
    offset = 0
    started = time.monotonic()
    next_delivery = started + budget.initial_delivery_delay
    print(
        f"[harness] waiting up to {budget.initial_delivery_delay}s for the unlock endpoint "
        "before delivering...",
        flush=True,
    )
    probe = _endpoint.Probe(spec, budget.probe_interval, started)
    delivery: Delivery | None = None
    try:
        while time.monotonic() < deadline:
            offset = _stream_new_serial(spec, offset)
            if _serial_contains(spec, _config.BOOT_OK_MARKER):
                print("\n[harness] boot-ok marker seen: LUKS root unlocked and booted.")
                return
            _require_qemu_running(spec, qemu)
            if delivery is None and probe.answered():
                next_delivery = time.monotonic()
                print(
                    f"\n[harness] the unlock endpoint answers after {next_delivery - started:.0f}s"
                )
            delivery, next_delivery = _schedule_delivery(spec, budget, delivery, next_delivery)
            time.sleep(_POLL_INTERVAL)
        raise RuntimeError(
            f"Boot-ok marker never appeared within {budget.unlock_timeout}s "
            f"(accel={spec.accel}).\n"
            f"{_serial_tail(spec, _SERIAL_TAIL_LINES_ON_TIMEOUT)}{_qemu_stderr_tail(spec)}"
            f"{_ssh_log_tail(spec)}{_client_tor_tail(spec)}"
        )
    finally:
        if delivery is not None:
            delivery.stop()


def _answers_within(spec: QemuSpec, qemu: subprocess.Popen, interval: int, seconds: int) -> bool:
    started = time.monotonic()
    probe = _endpoint.Probe(spec, interval, started)
    while time.monotonic() < started + seconds:
        _require_qemu_running(spec, qemu)
        if probe.answered():
            return True
        time.sleep(_POLL_INTERVAL)
    return False


@contextlib.contextmanager
def _started(spec: QemuSpec, budget: BootBudget) -> Iterator[subprocess.Popen]:
    spec.serial_log.unlink(missing_ok=True)
    print(f"\n========== booting in QEMU ({spec.arch}, accel={spec.accel}) ==========")
    print(f"Unlock target: {_unlock_target(spec)}  (budget {budget.unlock_timeout}s)")
    print("---- guest serial console ----", flush=True)
    with _qemu_stderr_path(spec).open("wb") as qemu_stderr:
        qemu = subprocess.Popen(
            _config.qemu_argv(spec),
            stdout=subprocess.DEVNULL,
            stderr=qemu_stderr,
        )
        try:
            yield qemu
        finally:
            _stop_qemu(qemu)


@contextlib.contextmanager
def running(spec: QemuSpec, budget: BootBudget) -> Iterator[subprocess.Popen]:
    with _started(spec, budget) as qemu:
        _await_boot_ok(spec, qemu, budget)
        yield qemu


def boot_and_unlock(spec: QemuSpec, budget: BootBudget) -> None:
    with running(spec, budget):
        pass


def unlock_without(spec: QemuSpec, budget: BootBudget, retired_onion: str) -> None:
    with _started(spec, budget) as qemu:
        if not _answers_within(spec, qemu, budget.probe_interval, budget.unlock_timeout):
            raise RuntimeError(
                f"The guest never answered at {spec.onion_address}.\n"
                f"{_serial_tail(spec, _SERIAL_TAIL_LINES_ON_TIMEOUT)}{_client_tor_tail(spec)}"
            )
        retired = replace(spec, onion_address=retired_onion)
        if _answers_within(retired, qemu, budget.probe_interval, RETIRED_WATCH):
            raise RuntimeError(f"The guest still answers at {retired_onion}.")
        _await_boot_ok(spec, qemu, budget)


def parse_env_file(path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in path.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            key, value = line.split("=", 1)
            result[key.strip()] = value.strip()
    return result
