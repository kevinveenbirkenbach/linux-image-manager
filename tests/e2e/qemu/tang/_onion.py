import base64
import contextlib
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from tests.e2e.qemu import _tor_net

RAW_KEY_BYTES = 32
HOSTNAME_TIMEOUT = 30
STOP_TIMEOUT = 15
AUTH_PREFIX = "descriptor:x25519:"
ONION_PORT = 80


@dataclass(frozen=True)
class OnionService:
    address: str
    client_auth_key: str


def _raw_key(der: bytes) -> str:
    return base64.b32encode(der[-RAW_KEY_BYTES:]).decode().rstrip("=")


def x25519_keys() -> tuple[str, str]:
    private = subprocess.run(
        ["openssl", "genpkey", "-algorithm", "X25519", "-outform", "DER"],
        capture_output=True,
        check=True,
    ).stdout
    public = subprocess.run(
        ["openssl", "pkey", "-inform", "DER", "-pubout", "-outform", "DER"],
        input=private,
        capture_output=True,
        check=True,
    ).stdout
    return _raw_key(private), _raw_key(public)


def _authorize(service_dir: Path, public: str) -> None:
    clients = service_dir / "authorized_clients"
    clients.mkdir(parents=True, mode=0o700)
    service_dir.chmod(0o700)
    (clients / "lim-e2e-guest.auth").write_text(f"{AUTH_PREFIX}{public}\n")


def _await_hostname(service_dir: Path, process: subprocess.Popen) -> str:
    hostname = service_dir / "hostname"
    deadline = time.monotonic() + HOSTNAME_TIMEOUT
    while time.monotonic() < deadline:
        if hostname.is_file() and hostname.read_text().strip():
            return hostname.read_text().strip()
        if process.poll() is not None:
            break
        time.sleep(1)
    raise RuntimeError(f"The Tang onion service wrote no hostname to {hostname}.")


def _argv(work_dir: Path, service_dir: Path, socket_path: Path) -> list[str]:
    torrc = work_dir / "tang-onion-torrc"
    torrc.write_text("")
    return [
        "tor",
        "-f",
        str(torrc),
        "--SocksPort",
        "0",
        "--DataDirectory",
        str(work_dir / "tang-onion-data"),
        "--HiddenServiceDir",
        str(service_dir),
        "--HiddenServicePort",
        f"{ONION_PORT} unix:{socket_path}",
        "--Log",
        f"notice file {work_dir / 'tang-onion.log'}",
    ]


@contextlib.contextmanager
def onion_service(work_dir: Path, socket_path: Path) -> Iterator[OnionService]:
    service_dir = work_dir / "tang-onion-service"
    private, public = x25519_keys()
    _authorize(service_dir, public)
    process = subprocess.Popen(
        _argv(work_dir, service_dir, socket_path),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        address = _await_hostname(service_dir, process)
        _tor_net.wait_for_bootstrap(work_dir / "tang-onion.log", process)
        yield OnionService(address, f"{AUTH_PREFIX}{private}")
    finally:
        process.terminate()
        try:
            process.wait(timeout=STOP_TIMEOUT)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=STOP_TIMEOUT)
