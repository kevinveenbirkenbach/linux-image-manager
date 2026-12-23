import contextlib
import os
import socket
import threading
import time
from collections.abc import Callable, Iterator

import pytest

from tests.e2e import tor_harness
from tests.e2e.qemu import config
from tests.e2e.qemu.boot import endpoint, unlock
from tests.e2e.qemu.timing import BootBudget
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

    def test_a_greeting_that_arrives_in_pieces_answers(self):
        server = socket.create_server(("127.0.0.1", 0))
        with _serving(server, lambda connection: _in_pieces(connection, b"SSH-")):
            assert endpoint.answers(_spec(direct_ssh_port=server.getsockname()[1]))

    def test_a_forwarded_port_without_a_guest_server_does_not_answer(self):
        with _guest(b"") as port:
            assert not endpoint.answers(_spec(direct_ssh_port=port))

    def test_a_closed_port_does_not_answer(self):
        assert not endpoint.answers(_spec(direct_ssh_port=tor_harness.free_port()))


class TestSocksReply:
    ACCEPTED = b"\x05\x00"
    HOST = b"\x07a.onion"

    @contextlib.contextmanager
    def _proxy(self, reply):
        def talk(connection: socket.socket) -> None:
            tor_harness.receive(connection, 3)
            _in_pieces(connection, self.ACCEPTED)
            connection.recv(endpoint.CONTROL_REPLY_BYTES)
            _in_pieces(connection, reply)

        server = socket.create_server(("127.0.0.1", 0))
        with _serving(server, talk):
            yield server.getsockname()[1]

    @pytest.mark.parametrize("address", [b"\x01" + bytes(4), b"\x04" + bytes(16), b"\x03" + HOST])
    def test_a_reply_that_arrives_in_pieces_is_read_to_its_end(self, address):
        reply = b"\x05\x00\x00" + address + bytes(2)
        with (
            self._proxy(reply + b"SSH-") as port,
            tor_harness.socks5_connect(port, "a.onion", endpoint.SSH_PORT, 10) as connection,
        ):
            assert tor_harness.receive(connection, 4) == b"SSH-"

    def test_a_proxy_that_hangs_up_inside_its_reply_does_not_answer(self, tmp_path, monkeypatch):
        monkeypatch.setattr(endpoint, "forget_failed_lookups", lambda _path: None)
        with self._proxy(b"\x05\x00") as port:
            spec = _spec(tor_control=tmp_path / "control", socks_port=port, onion_address="a.onion")
            assert not endpoint.answers(spec)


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


class Clock:
    def __init__(self):
        self.now = 1000

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(endpoint, "time", clock)
    monkeypatch.setattr(unlock, "time", clock)
    return clock


class TestProbe:
    def test_a_held_delivery_is_never_probed(self, monkeypatch):
        monkeypatch.setattr(endpoint, "answers", lambda _spec: pytest.fail("asked"))
        assert not endpoint.Probe(_spec(), None, 0).answered()

    def test_probes_keep_their_distance(self, monkeypatch, clock):
        asked = []
        monkeypatch.setattr(endpoint, "answers", lambda _spec: asked.append(clock.now))
        probe = endpoint.Probe(_spec(), 10, clock.now)
        for _ in range(25):
            probe.answered()
            clock.sleep(1)
        assert len(asked) == 3


class TestFirstDelivery:
    BUDGET = BootBudget(
        unlock_timeout=300, initial_delivery_delay=100, ssh_attempt_timeout=1, probe_interval=2
    )

    def _delivered_after(self, monkeypatch, clock, tmp_path, answers_after):
        started, deliveries = clock.now, []
        spec = _spec(work_dir=tmp_path, tor_control=tmp_path / "control")

        class Delivered:
            def __init__(self, _spec, _timeout):
                deliveries.append(clock.now - started)
                spec.serial_log.write_text(config.BOOT_OK_MARKER)

            def stop(self):
                pass

        monkeypatch.setattr(unlock, "Delivery", Delivered)
        monkeypatch.setattr(unlock, "_require_qemu_running", lambda *_args: None)
        monkeypatch.setattr(endpoint, "answers", lambda _s: clock.now - started >= answers_after)
        asked = []
        monkeypatch.setattr(endpoint, "forget_failed_lookups", asked.append)
        unlock._await_boot_ok(spec, None, self.BUDGET)
        assert len(asked) == len(deliveries) == 1
        return deliveries[0]

    def test_starts_when_the_guest_answers(self, monkeypatch, clock, tmp_path):
        assert self._delivered_after(monkeypatch, clock, tmp_path, 20) < 25

    def test_starts_at_the_latest_moment_without_an_answer(self, monkeypatch, clock, tmp_path):
        assert self._delivered_after(monkeypatch, clock, tmp_path, 10**6) == 100


class TestRetiredAddress:
    BUDGET = BootBudget(
        unlock_timeout=300, initial_delivery_delay=100, ssh_attempt_timeout=1, probe_interval=11
    )

    def _unlock(self, monkeypatch, tmp_path, clock, answers_after):
        started, unlocked = clock.now, []
        spec = _spec(work_dir=tmp_path, onion_address="new.onion")
        monkeypatch.setattr(unlock, "_started", lambda _spec, _budget: contextlib.nullcontext())
        monkeypatch.setattr(unlock, "_require_qemu_running", lambda *_args: None)
        monkeypatch.setattr(unlock, "_await_boot_ok", lambda *_args: unlocked.append(clock.now))
        monkeypatch.setattr(
            endpoint,
            "answers",
            lambda asked: clock.now - started >= answers_after[asked.onion_address],
        )
        unlock.unlock_without(spec, self.BUDGET, "old.onion")
        return unlocked

    def test_a_silent_old_address_beside_an_answering_new_one_unlocks(
        self, monkeypatch, tmp_path, clock
    ):
        answers_after = {"new.onion": 30, "old.onion": 10**6}
        assert len(self._unlock(monkeypatch, tmp_path, clock, answers_after)) == 1

    @pytest.mark.parametrize("delay", [0, 45])
    def test_an_old_address_that_still_answers_fails(self, monkeypatch, tmp_path, clock, delay):
        answers_after = {"new.onion": 30, "old.onion": 30 + delay}
        with pytest.raises(RuntimeError, match=r"still answers at old\.onion"):
            self._unlock(monkeypatch, tmp_path, clock, answers_after)

    def test_a_guest_without_a_network_proves_nothing(self, monkeypatch, tmp_path, clock):
        answers_after = {"new.onion": 10**6, "old.onion": 10**6}
        with pytest.raises(RuntimeError, match=r"never answered at new\.onion"):
            self._unlock(monkeypatch, tmp_path, clock, answers_after)


def test_a_delivery_ends_with_its_boot(monkeypatch, tmp_path):
    spec, session = _spec(work_dir=tmp_path), tmp_path / "session"
    script = f"echo $$ >{session}; echo {config.BOOT_OK_MARKER} >{spec.serial_log}; exec sleep 60"
    monkeypatch.setattr(config, "ssh_argv", lambda _spec: ["sh", "-c", script])
    monkeypatch.setattr(unlock, "_require_qemu_running", lambda *_args: None)
    unlock._await_boot_ok(spec, None, BootBudget(30, 0, 30, None))
    with pytest.raises(ProcessLookupError):
        os.kill(int(session.read_text()), 0)
