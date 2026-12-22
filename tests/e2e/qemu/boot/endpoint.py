import socket
import time
from dataclasses import dataclass
from pathlib import Path

from tests.e2e import tor_harness
from tests.e2e.qemu.config import QemuSpec

SSH_PORT = 22
SSH_GREETING = b"SSH-"
DIRECT_TIMEOUT = 2
ONION_TIMEOUT = 20
CONTROL_TIMEOUT = 5
CONTROL_REPLY_BYTES = 1024
_FORGET_FAILED_LOOKUPS = b"AUTHENTICATE\r\nSIGNAL NEWNYM\r\nQUIT\r\n"


def forget_failed_lookups(control_socket: Path) -> None:
    # A Tor client asks no onion directory twice within 15 minutes: without NEWNYM, one
    # lookup before the guest published its address blocks every later one.
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as control:
        control.settimeout(CONTROL_TIMEOUT)
        control.connect(str(control_socket))
        control.sendall(_FORGET_FAILED_LOOKUPS)
        reply = b""
        while chunk := control.recv(CONTROL_REPLY_BYTES):
            reply += chunk
    if not reply.startswith(b"250 OK\r\n250 OK\r\n"):
        raise RuntimeError(f"The Tor client refused to forget its failed lookups: {reply!r}")


def _greets(connection: socket.socket) -> bool:
    return connection.recv(len(SSH_GREETING), socket.MSG_WAITALL) == SSH_GREETING


def _direct_answers(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=DIRECT_TIMEOUT) as connection:
            return _greets(connection)
    except OSError:
        return False


def _onion_answers(spec: QemuSpec) -> bool:
    if spec.tor_control is None:
        return False
    forget_failed_lookups(spec.tor_control)
    try:
        with tor_harness.socks5_connect(
            spec.socks_port, spec.onion_address, SSH_PORT, ONION_TIMEOUT
        ) as connection:
            return _greets(connection)
    except (OSError, RuntimeError):
        return False


def answers(spec: QemuSpec) -> bool:
    if spec.direct_ssh_port:
        return _direct_answers(spec.direct_ssh_port)
    return _onion_answers(spec)


@dataclass
class Probe:
    spec: QemuSpec
    interval: int | None
    next_probe: float

    def answered(self) -> bool:
        if self.interval is None or time.monotonic() < self.next_probe:
            return False
        self.next_probe = time.monotonic() + self.interval
        return answers(self.spec)
