import contextlib
import socket
import threading
import time
from collections.abc import Callable, Iterator

import pytest

from tests.e2e import _tor_harness
from tests.e2e.qemu.boot import _endpoint
from tests.e2e.vm.test_qemu_harness_unit import _spec

GRANTED = b"250 OK\r\n250 OK\r\n250 closing connection\r\n"
BETWEEN_PIECES = 0.02


@contextlib.contextmanager
def _serving(server: socket.socket, talk: Callable[[socket.socket], None]) -> Iterator[None]:
    def serve() -> None:
        connection, _ = server.accept()
        with connection:
            talk(connection)

    server.listen(1)
    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield
    finally:
        thread.join(timeout=10)
        server.close()


@contextlib.contextmanager
def _guest(greeting: bytes) -> Iterator[int]:
    server = socket.create_server(("127.0.0.1", 0))
    with _serving(server, lambda connection: connection.sendall(greeting)):
        yield server.getsockname()[1]


def _in_pieces(connection: socket.socket, reply: bytes) -> None:
    connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    for position in range(len(reply)):
        connection.sendall(reply[position : position + 1])
        time.sleep(BETWEEN_PIECES)


@contextlib.contextmanager
def _tor_control(path, reply: bytes) -> Iterator[list[bytes]]:
    received = []

    def talk(connection: socket.socket) -> None:
        received.append(connection.recv(_endpoint.CONTROL_REPLY_BYTES))
        connection.sendall(reply)

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    with _serving(server, talk):
        yield received


class TestDirectAnswer:
    def test_a_greeting_ssh_server_answers(self):
        with _guest(b"SSH-2.0-dropbear\r\n") as port:
            assert _endpoint.answers(_spec(direct_ssh_port=port))

    def test_a_greeting_that_arrives_in_pieces_answers(self):
        server = socket.create_server(("127.0.0.1", 0))
        with _serving(server, lambda connection: _in_pieces(connection, b"SSH-")):
            assert _endpoint.answers(_spec(direct_ssh_port=server.getsockname()[1]))

    def test_a_forwarded_port_without_a_guest_server_does_not_answer(self):
        with _guest(b"") as port:
            assert not _endpoint.answers(_spec(direct_ssh_port=port))

    def test_a_closed_port_does_not_answer(self):
        assert not _endpoint.answers(_spec(direct_ssh_port=_tor_harness.free_port()))


class TestSocksReply:
    ACCEPTED = b"\x05\x00"
    HOST = b"\x07a.onion"

    @contextlib.contextmanager
    def _proxy(self, reply):
        def talk(connection: socket.socket) -> None:
            _tor_harness.receive(connection, 3)
            _in_pieces(connection, self.ACCEPTED)
            connection.recv(_endpoint.CONTROL_REPLY_BYTES)
            _in_pieces(connection, reply)

        server = socket.create_server(("127.0.0.1", 0))
        with _serving(server, talk):
            yield server.getsockname()[1]

    @pytest.mark.parametrize("address", [b"\x01" + bytes(4), b"\x04" + bytes(16), b"\x03" + HOST])
    def test_a_reply_that_arrives_in_pieces_is_read_to_its_end(self, address):
        reply = b"\x05\x00\x00" + address + bytes(2)
        with (
            self._proxy(reply + b"SSH-") as port,
            _tor_harness.socks5_connect(port, "a.onion", _endpoint.SSH_PORT, 10) as connection,
        ):
            assert _tor_harness.receive(connection, 4) == b"SSH-"

    def test_a_proxy_that_hangs_up_inside_its_reply_does_not_answer(self, tmp_path, monkeypatch):
        monkeypatch.setattr(_endpoint, "forget_failed_lookups", lambda _path: None)
        with self._proxy(b"\x05\x00") as port:
            spec = _spec(tor_control=tmp_path / "control", socks_port=port, onion_address="a.onion")
            assert not _endpoint.answers(spec)


class TestOnionAnswer:
    def test_every_lookup_starts_without_the_failed_ones_before(self, tmp_path, monkeypatch):
        order = []

        def unpublished(*_arguments):
            order.append("lookup")
            raise RuntimeError("SOCKS5 CONNECT failed")

        monkeypatch.setattr(
            _endpoint, "forget_failed_lookups", lambda _path: order.append("forget")
        )
        monkeypatch.setattr(_tor_harness, "socks5_connect", unpublished)
        spec = _spec(tor_control=tmp_path / "control")
        assert not _endpoint.answers(spec)
        assert not _endpoint.answers(spec)
        assert order == ["forget", "lookup", "forget", "lookup"]

    def test_a_client_without_a_control_socket_is_never_asked_early(self, monkeypatch):
        monkeypatch.setattr(
            _tor_harness, "socks5_connect", lambda *_arguments: pytest.fail("asked")
        )
        assert not _endpoint.answers(_spec(tor_control=None))

    def test_a_refusing_control_socket_is_an_error(self, tmp_path):
        control = tmp_path / "control"
        with (
            _tor_control(control, b"515 Authentication failed\r\n"),
            pytest.raises(RuntimeError, match="515 Authentication failed"),
        ):
            _endpoint.forget_failed_lookups(control)

    def test_a_granting_control_socket_gets_one_new_identity_request(self, tmp_path):
        control = tmp_path / "control"
        with _tor_control(control, GRANTED) as received:
            _endpoint.forget_failed_lookups(control)
        assert received[0].count(b"NEWNYM") == 1


def test_a_try_that_was_given_up_does_not_use_up_the_fake_server():
    port = _tor_harness.free_port()
    dropbear = _tor_harness.FakeDropbear(port)
    dropbear.start()
    socket.create_connection(("127.0.0.1", port), timeout=5).close()
    with socket.create_connection(("127.0.0.1", port), timeout=5) as stream:
        stream.sendall(b"secret\n")
        assert _tor_harness.receive(stream, 9) == b"UNLOCKED\n"
    dropbear.stop()
    assert dropbear.received == b"secret"
