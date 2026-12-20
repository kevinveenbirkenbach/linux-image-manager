import contextlib
import hashlib
import json
import os
import socket
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from tests.e2e.fixtures import account

SLIRP_HOST = "10.0.2.2"
WINDOW_MINUTES = 10
GRACE_MINUTES = 10
RETRY_SECONDS = 15
SCHEMA_VERSION = 1
WG_INTERFACE = "wg-lim-e2e"
WG_HOST = "10.77.0.1"
WG_GUEST = "10.77.0.2"
WG_PREFIX = 24
WG_KEEPALIVE = 5
WG_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "tang" / "wireguard.sh"


@dataclass(frozen=True)
class Keys:
    private: str
    public: str


def free_port(kind: socket.SocketKind) -> int:
    with socket.socket(socket.AF_INET, kind) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def unanswered_relay_url() -> str:
    return f"http://{SLIRP_HOST}:{free_port(socket.SOCK_STREAM)}"


def private_file(path: Path, text: str) -> Path:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def write_config(path: Path, transport: str, section: dict[str, str]) -> str:
    data = {
        "version": SCHEMA_VERSION,
        "transport": transport,
        "relay_address": SLIRP_HOST,
        "window_minutes": WINDOW_MINUTES,
        "grace_minutes": GRACE_MINUTES,
        "retry_seconds": RETRY_SECONDS,
        transport: section,
    }
    text = json.dumps(data, indent=2) + "\n"
    private_file(path, text)
    return hashlib.sha256(text.encode()).hexdigest()


def wireguard_keys() -> Keys:
    private = subprocess.run(["wg", "genkey"], capture_output=True, text=True, check=True).stdout
    public = subprocess.run(
        ["wg", "pubkey"], input=private, capture_output=True, text=True, check=True
    ).stdout
    return Keys(private.strip(), public.strip())


def guest_wireguard_config(guest: Keys, host_public: str, port: int) -> str:
    return (
        "[Interface]\n"
        f"PrivateKey = {guest.private}\n"
        f"Address = {WG_GUEST}/32\n"
        "\n"
        "[Peer]\n"
        f"PublicKey = {host_public}\n"
        f"Endpoint = {SLIRP_HOST}:{port}\n"
        f"AllowedIPs = {WG_HOST}/32\n"
        f"PersistentKeepalive = {WG_KEEPALIVE}\n"
    )


@contextlib.contextmanager
def wireguard_tunnel(work_dir: Path, port: int, host: Keys, guest_public: str) -> Iterator[str]:
    key_file = private_file(work_dir / "wg-host.key", host.private + "\n")
    account.sudo(
        [
            "bash",
            str(WG_SCRIPT),
            "up",
            WG_INTERFACE,
            str(port),
            str(key_file),
            guest_public,
            f"{WG_HOST}/{WG_PREFIX}",
            WG_GUEST,
        ],
        None,
    )
    try:
        yield WG_HOST
    finally:
        account.sudo(["bash", str(WG_SCRIPT), "down", WG_INTERFACE], None)
