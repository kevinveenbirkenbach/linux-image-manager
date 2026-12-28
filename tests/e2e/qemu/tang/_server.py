import collections
import contextlib
import socket
import socketserver
import subprocess
import threading
from collections.abc import Iterator
from pathlib import Path

TANGD = Path("/usr/libexec/tangd")
TANGD_KEYGEN = Path("/usr/libexec/tangd-keygen")
MODES = ("drop", "stall", "serve", "refuse")
HEADER_END = b"\r\n\r\n"
READ_CHUNK = 4096
STALL_POLL = 1.0
BACKEND_TIMEOUT = 30
RECOVERY_PREFIX = "/rec"
REFUSAL = b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
ADV_REQUEST = b"GET /adv HTTP/1.1\r\nHost: tang\r\nConnection: close\r\n\r\n"


def _content_length(head: bytes) -> int:
    for line in head.split(b"\r\n")[1:]:
        name, _, value = line.partition(b":")
        if name.strip().lower() == b"content-length":
            return int(value.strip())
    return 0


def read_request(connection: socket.socket) -> bytes:
    data = b""
    while HEADER_END not in data:
        chunk = connection.recv(READ_CHUNK)
        if not chunk:
            return data
        data += chunk
    head, _, body = data.partition(HEADER_END)
    missing = _content_length(head) - len(body)
    while missing > 0:
        chunk = connection.recv(READ_CHUNK)
        if not chunk:
            break
        body += chunk
        missing -= len(chunk)
    return head + HEADER_END + body


def request_path(request: bytes) -> str:
    fields = request.split(b"\r\n", 1)[0].split()
    return fields[1].decode() if len(fields) > 1 else ""


def response_body(response: bytes) -> bytes:
    head, found, body = response.partition(HEADER_END)
    status = head.split(b"\r\n", 1)[0].split()
    if not found or len(status) < 2 or status[1] != b"200":
        raise RuntimeError(f"Tang answered no 200 response: {head[:200]!r}")
    return body


class TangFront:
    def __init__(self, backend: list[str], mode: str) -> None:
        self.backend = backend
        self.counts: collections.Counter[str] = collections.Counter()
        self._mode = mode
        self._lock = threading.Lock()
        self._contacted = threading.Event()
        self._closing = threading.Event()

    @property
    def mode(self) -> str:
        with self._lock:
            return self._mode

    def switch(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"Unknown Tang front mode {mode!r}.")
        with self._lock:
            self._mode = mode

    def restart(self, mode: str) -> None:
        self.switch(mode)
        with self._lock:
            self.counts.clear()
        self._contacted.clear()

    def open_after_contact(self, delay: float) -> threading.Thread:
        def wait_then_serve() -> None:
            self._contacted.wait()
            if not self._closing.wait(delay):
                self.switch("serve")

        thread = threading.Thread(target=wait_then_serve, daemon=True)
        thread.start()
        return thread

    def close(self) -> None:
        self._closing.set()
        self._contacted.set()

    def _count(self, event: str) -> None:
        with self._lock:
            self.counts[event] += 1
        self._contacted.set()

    def _stall(self, connection: socket.socket) -> None:
        connection.settimeout(STALL_POLL)
        while not self._closing.is_set():
            with contextlib.suppress(TimeoutError):
                if not connection.recv(READ_CHUNK):
                    return

    def answer(self, request: bytes) -> bytes:
        done = subprocess.run(
            self.backend, input=request, capture_output=True, check=True, timeout=BACKEND_TIMEOUT
        )
        return done.stdout

    def handle(self, connection: socket.socket) -> None:
        mode = self.mode
        if mode in ("drop", "stall"):
            self._count(mode)
            if mode == "stall":
                self._stall(connection)
            return
        request = read_request(connection)
        recovery = request_path(request).startswith(RECOVERY_PREFIX)
        if mode == "refuse" and recovery:
            connection.sendall(REFUSAL)
            self._count("refused")
            return
        connection.sendall(self.answer(request))
        self._count("recovered" if recovery else "advertised")


class _Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        self.server.front.handle(self.request)


class _TcpServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


class _UnixServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


@contextlib.contextmanager
def _serving(front: TangFront, server: socketserver.BaseServer) -> Iterator[TangFront]:
    server.front = front
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield front
    finally:
        front.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def listen_tcp(front: TangFront, address: str, port: int) -> contextlib.AbstractContextManager:
    return _serving(front, _TcpServer((address, port), _Handler))


def listen_unix(front: TangFront, path: Path) -> contextlib.AbstractContextManager:
    return _serving(front, _UnixServer(str(path), _Handler))


def tangd_backend(database: Path) -> list[str]:
    return [str(TANGD), str(database)]


def create_database(database: Path) -> None:
    database.mkdir(mode=0o700)
    subprocess.run([str(TANGD_KEYGEN), str(database)], check=True)


def export_advertisement(backend: list[str], target: Path) -> None:
    done = subprocess.run(
        backend, input=ADV_REQUEST, capture_output=True, check=True, timeout=BACKEND_TIMEOUT
    )
    target.write_bytes(response_body(done.stdout))
