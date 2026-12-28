import contextlib
import socket
import struct
import subprocess
import threading
import time
from pathlib import Path

KEYGEN_TIMEOUT = 30
BOOTSTRAP_TIMEOUT = 180
ONION_PUBLISH_TIMEOUT = 180
ONION_CONNECT_TIMEOUT = 30


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def generate_onion_keys(onion_dir: Path, data_dir: Path) -> str:
    onion_dir.mkdir(parents=True, exist_ok=True)
    onion_dir.chmod(0o700)
    empty_torrc = data_dir.parent / "keygen-torrc"
    empty_torrc.write_text("")
    process = subprocess.Popen(
        [
            "tor",
            "-f",
            str(empty_torrc),
            "--DisableNetwork",
            "1",
            "--DataDirectory",
            str(data_dir),
            "--HiddenServiceDir",
            str(onion_dir),
            "--HiddenServicePort",
            "22 127.0.0.1:22",
            "--SocksPort",
            "0",
            "--RunAsDaemon",
            "0",
            "--Log",
            "notice stderr",
        ],
        stderr=subprocess.DEVNULL,
    )
    hostname = onion_dir / "hostname"
    try:
        deadline = time.monotonic() + KEYGEN_TIMEOUT
        while time.monotonic() < deadline:
            if hostname.is_file() and hostname.read_text().strip():
                break
            time.sleep(0.5)
    finally:
        process.terminate()
        process.wait(timeout=10)
    if not (hostname.is_file() and hostname.read_text().strip()):
        raise RuntimeError("Offline onion key generation produced no hostname.")
    return hostname.read_text().strip()


def start_onion_service(
    torrc_path: Path, socks_port: int, control_socket: Path, log_path: Path
) -> subprocess.Popen:
    return subprocess.Popen(
        [
            "tor",
            "-f",
            str(torrc_path),
            "--SocksPort",
            str(socks_port),
            "--ControlSocket",
            str(control_socket),
            "--Log",
            f"[rend]info [*]notice file {log_path}",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def wait_bootstrapped(log_path: Path, process: subprocess.Popen) -> None:
    deadline = time.monotonic() + BOOTSTRAP_TIMEOUT
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Tor exited early (code {process.returncode}).")
        if log_path.is_file() and "Bootstrapped 100%" in log_path.read_text():
            return
        time.sleep(1)
    raise RuntimeError("Tor did not bootstrap in time.")


def receive(sock: socket.socket, count: int) -> bytes:
    data = b""
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise ConnectionError(f"The connection ended after {len(data)} of {count} bytes.")
        data += chunk
    return data


def _socks5_handshake(
    sock: socket.socket, onion_host: str, onion_port: int, timeout: float
) -> None:
    sock.sendall(b"\x05\x01\x00")
    if receive(sock, 2) != b"\x05\x00":
        raise RuntimeError("SOCKS5 handshake rejected.")
    host = onion_host.encode()
    request = b"\x05\x01\x00\x03" + bytes([len(host)]) + host + struct.pack(">H", onion_port)
    sock.settimeout(timeout)
    sock.sendall(request)
    _version, code, _reserved, atyp = receive(sock, 4)
    if code != 0x00:
        raise RuntimeError(f"SOCKS5 CONNECT failed (reply code {code}).")
    tail = {0x01: 4, 0x04: 16}.get(atyp)
    if tail is None:
        tail = receive(sock, 1)[0]
    receive(sock, tail + 2)


def socks5_connect(
    socks_port: int, onion_host: str, onion_port: int, timeout: float
) -> socket.socket:
    sock = socket.create_connection(("127.0.0.1", socks_port), timeout=30)
    try:
        _socks5_handshake(sock, onion_host, onion_port, timeout)
    except (OSError, RuntimeError):
        sock.close()
        raise
    return sock


class FakeDropbear:
    def __init__(self, port: int) -> None:
        self.port = port
        self.received: bytes | None = None
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(("127.0.0.1", port))
        self._server.listen(1)
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _serve(self) -> None:
        self._server.settimeout(BOOTSTRAP_TIMEOUT + ONION_PUBLISH_TIMEOUT)
        with contextlib.suppress(OSError):
            while not self.received:
                conn, _ = self._server.accept()
                with conn, contextlib.suppress(OSError):
                    conn.settimeout(ONION_CONNECT_TIMEOUT)
                    self.received = conn.recv(4096).strip()
                    conn.sendall(b"UNLOCKED\n")

    def stop(self) -> None:
        self._server.close()
        self._thread.join(timeout=5)


def write_test_torrc(path: Path, data_dir: Path, onion_dir: Path, backend_port: int) -> None:
    path.write_text(
        f"DataDirectory {data_dir}\n"
        f"HiddenServiceDir {onion_dir}\n"
        f"HiddenServicePort 22 127.0.0.1:{backend_port}\n"
        "SocksPort 0\n"
    )
