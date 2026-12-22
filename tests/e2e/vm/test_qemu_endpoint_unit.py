import contextlib
import socket
import threading
from collections.abc import Callable, Iterator

import pytest

from tests.e2e import tor_harness
from tests.e2e.qemu.boot import endpoint
from tests.e2e.vm.test_qemu_harness_unit import _spec

GRANTED = b"250 OK\r\n250 OK\r\n250 closing connection\r\n"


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


@contextlib.contextmanager
def _tor_control(path, reply: bytes) -> Iterator[list[bytes]]:
    received = []

    def talk(connection: socket.socket) -> None:
        received.append(connection.recv(endpoint.CONTROL_REPLY_BYTES))
        connection.sendall(reply)

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    with _serving(server, talk):
        yield received


class TestDirectAnswer:
    def test_a_greeting_ssh_server_answers(self):
        with _guest(b"SSH-2.0-dropbear\r\n") as port:
            assert endpoint.answers(_spec(direct_ssh_port=port))

    def test_a_forwarded_port_without_a_guest_server_does_not_answer(self):
        with _guest(b"") as port:
            assert not endpoint.answers(_spec(direct_ssh_port=port))

    def test_a_closed_port_does_not_answer(self):
        assert not endpoint.answers(_spec(direct_ssh_port=tor_harness.free_port()))


class TestOnionAnswer:
    def test_every_lookup_starts_without_the_failed_ones_before(self, tmp_path, monkeypatch):
        order = []

        def unpublished(*_arguments):
            order.append("lookup")
            raise RuntimeError("SOCKS5 CONNECT failed")

        monkeypatch.setattr(endpoint, "forget_failed_lookups", lambda _path: order.append("forget"))
        monkeypatch.setattr(tor_harness, "socks5_connect", unpublished)
        spec = _spec(tor_control=tmp_path / "control")
        assert not endpoint.answers(spec)
        assert not endpoint.answers(spec)
        assert order == ["forget", "lookup", "forget", "lookup"]

    def test_a_client_without_a_control_socket_is_never_asked_early(self, monkeypatch):
        monkeypatch.setattr(tor_harness, "socks5_connect", lambda *_arguments: pytest.fail("asked"))
        assert not endpoint.answers(_spec(tor_control=None))

    def test_a_refusing_control_socket_is_an_error(self, tmp_path):
        control = tmp_path / "control"
        with (
            _tor_control(control, b"515 Authentication failed\r\n"),
            pytest.raises(RuntimeError, match="515 Authentication failed"),
        ):
            endpoint.forget_failed_lookups(control)

    def test_a_granting_control_socket_gets_one_new_identity_request(self, tmp_path):
        control = tmp_path / "control"
        with _tor_control(control, GRANTED) as received:
            endpoint.forget_failed_lookups(control)
        assert received[0].count(b"NEWNYM") == 1


class TestProbe:
    def test_a_held_delivery_is_never_probed(self, monkeypatch):
        monkeypatch.setattr(endpoint, "answers", lambda _spec: pytest.fail("asked"))
        assert not endpoint.Probe(_spec(), None, 0).answered()

    def test_probes_keep_their_distance(self, monkeypatch):
        clock = iter([100, 100, 105, 110, 110])
        asked = []
        monkeypatch.setattr(endpoint.time, "monotonic", lambda: next(clock))
        monkeypatch.setattr(endpoint, "answers", asked.append)
        probe = endpoint.Probe(_spec(), 10, 100)
        for _ in range(3):
            probe.answered()
        assert len(asked) == 2
