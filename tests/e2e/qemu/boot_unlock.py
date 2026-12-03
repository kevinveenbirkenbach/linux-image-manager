import contextlib
import subprocess
import threading
import time
from pathlib import Path

from tests.e2e.qemu import config
from tests.e2e.qemu.config import QemuSpec

UNLOCK_TIMEOUT = 480
DELIVERY_INTERVAL = 8
INITIAL_DELIVERY_DELAY = 100
_DIRECT_INITIAL_DELIVERY_DELAY = 15
_SSH_ATTEMPT_TIMEOUT = 45
_POLL_INTERVAL = 2
_PROMPT_WAIT = 4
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


def _ssh_log_path(spec: QemuSpec) -> Path:
    return spec.work_dir / "ssh-delivery.log"


def _ssh_log_tail(spec: QemuSpec) -> str:
    path = _ssh_log_path(spec)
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


def _deliver_holding_session_open(spec: QemuSpec) -> None:
    log_file = _ssh_log_path(spec).open("a")
    log_file.write("--- delivery attempt ---\n")
    log_file.flush()
    proc = subprocess.Popen(
        config.ssh_argv(spec),
        stdin=subprocess.PIPE,
        stdout=log_file,
        stderr=log_file,
        text=True,
    )
    try:
        time.sleep(_PROMPT_WAIT)
        if proc.poll() is None and proc.stdin is not None:
            try:
                proc.stdin.write(spec.passphrase + "\n")
                proc.stdin.flush()
            except OSError:
                pass
        proc.wait(timeout=_SSH_ATTEMPT_TIMEOUT)
    except subprocess.TimeoutExpired:
        proc.kill()
    finally:
        if proc.stdin is not None:
            with contextlib.suppress(OSError):
                proc.stdin.close()
        log_file.close()


def _unlock_target(spec: QemuSpec) -> tuple[str, int]:
    if spec.direct_ssh_port:
        target = f"127.0.0.1:{spec.direct_ssh_port} -> guest dropbear (direct)"
        return target, _DIRECT_INITIAL_DELIVERY_DELAY
    return f"{spec.onion_address}:22 (Tor onion)", INITIAL_DELIVERY_DELAY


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
    delivery: threading.Thread | None,
    next_delivery: float,
) -> tuple[threading.Thread | None, float]:
    idle = delivery is None or not delivery.is_alive()
    if not idle or time.monotonic() < next_delivery:
        return delivery, next_delivery
    print("\n[harness] delivering passphrase (holding session open) ...", flush=True)
    delivery = threading.Thread(target=_deliver_holding_session_open, args=(spec,), daemon=True)
    delivery.start()
    return delivery, time.monotonic() + DELIVERY_INTERVAL


def _await_boot_ok(spec: QemuSpec, qemu: subprocess.Popen, initial_delay: int) -> None:
    deadline = time.monotonic() + UNLOCK_TIMEOUT
    offset = 0
    next_delivery = time.monotonic() + initial_delay
    print(
        f"[harness] waiting {initial_delay}s for the unlock endpoint before delivering...",
        flush=True,
    )
    delivery: threading.Thread | None = None
    while time.monotonic() < deadline:
        offset = _stream_new_serial(spec, offset)
        if _serial_contains(spec, config.BOOT_OK_MARKER):
            print("\n[harness] boot-ok marker seen: LUKS root unlocked and booted.")
            return
        _require_qemu_running(spec, qemu)
        delivery, next_delivery = _schedule_delivery(spec, delivery, next_delivery)
        time.sleep(_POLL_INTERVAL)
    raise RuntimeError(
        f"Boot-ok marker never appeared within {UNLOCK_TIMEOUT}s.\n"
        f"{_serial_tail(spec, _SERIAL_TAIL_LINES_ON_TIMEOUT)}{_qemu_stderr_tail(spec)}"
        f"{_ssh_log_tail(spec)}{_client_tor_tail(spec)}"
    )


def boot_and_unlock(spec: QemuSpec) -> None:
    spec.serial_log.unlink(missing_ok=True)
    target, initial_delay = _unlock_target(spec)
    print(f"\n========== booting in QEMU ({spec.arch}, accel={spec.accel}) ==========")
    print(f"Unlock target: {target}  (budget {UNLOCK_TIMEOUT}s)")
    print("---- guest serial console ----", flush=True)
    with _qemu_stderr_path(spec).open("wb") as qemu_stderr:
        qemu = subprocess.Popen(
            config.qemu_argv(spec),
            stdout=subprocess.DEVNULL,
            stderr=qemu_stderr,
        )
        try:
            _await_boot_ok(spec, qemu, initial_delay)
        finally:
            _stop_qemu(qemu)


def parse_env_file(path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in path.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            key, value = line.split("=", 1)
            result[key.strip()] = value.strip()
    return result
