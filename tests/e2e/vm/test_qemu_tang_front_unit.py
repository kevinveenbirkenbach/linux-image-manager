import contextlib
import socket
import sys
import time
from pathlib import Path

import pytest

from tests.e2e.qemu.tang import _server

FAKE_TANGD = Path(_server.__file__).with_name("_fake_tangd.py")
BACKEND = [sys.executable, str(FAKE_TANGD)]
WAIT_SECONDS = 5


def _exchange(path: Path, request: bytes) -> bytes:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(WAIT_SECONDS)
        client.connect(str(path))
        try:
            client.sendall(request)
            client.shutdown(socket.SHUT_WR)
        except BrokenPipeError:
            return b""
        received = b""
        with contextlib.suppress(ConnectionResetError):
            while chunk := client.recv(_server.READ_CHUNK):
                received += chunk
        return received


def _get(target: str) -> bytes:
    return f"GET {target} HTTP/1.1\r\nHost: tang\r\n\r\n".encode()


def _post(target: str, body: bytes) -> bytes:
    head = f"POST {target} HTTP/1.1\r\nHost: tang\r\nContent-Length: {len(body)}\r\n\r\n"
    return head.encode() + body


def _await(condition) -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.05)


def test_serving_front_passes_recovery_to_the_backend(tmp_path):
    front = _server.TangFront(BACKEND, "serve")
    sock = tmp_path / "tang.sock"
    with _server.listen_unix(front, sock):
        answer = _exchange(sock, _post("/rec/kid", b'{"x": 1}'))
    assert _server.response_body(answer) == b"answer /rec/kid"
    assert front.counts == {"recovered": 1}


def test_refusing_front_answers_adv_but_refuses_recovery(tmp_path):
    front = _server.TangFront(BACKEND, "refuse")
    sock = tmp_path / "tang.sock"
    with _server.listen_unix(front, sock):
        adv = _exchange(sock, _get("/adv"))
        refused = _exchange(sock, _post("/rec/kid", b"{}"))
    assert _server.response_body(adv) == b"answer /adv"
    with pytest.raises(RuntimeError, match="no 200"):
        _server.response_body(refused)
    assert front.counts == {"advertised": 1, "refused": 1}


def test_dropping_front_closes_without_an_answer(tmp_path):
    front = _server.TangFront(BACKEND, "drop")
    sock = tmp_path / "tang.sock"
    with _server.listen_unix(front, sock):
        assert _exchange(sock, _get("/adv")) == b""
    assert front.counts == {"drop": 1}


def test_late_front_serves_after_the_first_contact(tmp_path):
    front = _server.TangFront(BACKEND, "drop")
    sock = tmp_path / "tang.sock"
    with _server.listen_unix(front, sock):
        front.open_after_contact(0)
        first = _exchange(sock, _post("/rec/kid", b"{}"))
        _await(lambda: front.mode == "serve")
        second = _exchange(sock, _post("/rec/kid", b"{}"))
    assert first == b""
    assert _server.response_body(second) == b"answer /rec/kid"
    assert front.counts == {"drop": 1, "recovered": 1}


def test_stalling_front_holds_the_connection_until_the_client_leaves(tmp_path):
    front = _server.TangFront(BACKEND, "stall")
    sock = tmp_path / "tang.sock"
    with _server.listen_unix(front, sock):
        assert _exchange(sock, _get("/adv")) == b""
    assert front.counts == {"stall": 1}


def test_advertisement_export_keeps_only_the_body(tmp_path):
    target = tmp_path / "adv.json"
    _server.export_advertisement(BACKEND, target)
    assert target.read_bytes() == b"answer /adv"
