import contextlib
import os

import pytest

from tests.e2e.qemu import _config
from tests.e2e.qemu._timing import BootBudget
from tests.e2e.qemu.boot import _endpoint, _unlock
from tests.e2e.vm.test_qemu_harness_unit import _spec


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
    monkeypatch.setattr(_endpoint, "time", clock)
    monkeypatch.setattr(_unlock, "time", clock)
    return clock


class TestProbe:
    def test_a_held_delivery_is_never_probed(self, monkeypatch):
        monkeypatch.setattr(_endpoint, "answers", lambda _spec: pytest.fail("asked"))
        assert not _endpoint.Probe(_spec(), None, 0).answered()

    def test_probes_keep_their_distance(self, monkeypatch, clock):
        asked = []
        monkeypatch.setattr(_endpoint, "answers", lambda _spec: asked.append(clock.now))
        probe = _endpoint.Probe(_spec(), 10, clock.now)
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
                spec.serial_log.write_text(_config.BOOT_OK_MARKER)

            def stop(self):
                pass

        monkeypatch.setattr(_unlock, "Delivery", Delivered)
        monkeypatch.setattr(_unlock, "_require_qemu_running", lambda *_args: None)
        monkeypatch.setattr(_endpoint, "answers", lambda _s: clock.now - started >= answers_after)
        asked = []
        monkeypatch.setattr(_endpoint, "forget_failed_lookups", asked.append)
        _unlock._await_boot_ok(spec, None, self.BUDGET)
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
        monkeypatch.setattr(_unlock, "_started", lambda _spec, _budget: contextlib.nullcontext())
        monkeypatch.setattr(_unlock, "_require_qemu_running", lambda *_args: None)
        monkeypatch.setattr(_unlock, "_await_boot_ok", lambda *_args: unlocked.append(clock.now))
        monkeypatch.setattr(
            _endpoint,
            "answers",
            lambda asked: clock.now - started >= answers_after[asked.onion_address],
        )
        _unlock.unlock_without(spec, self.BUDGET, "old.onion")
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
    script = f"echo $$ >{session}; echo {_config.BOOT_OK_MARKER} >{spec.serial_log}; exec sleep 60"
    monkeypatch.setattr(_config, "ssh_argv", lambda _spec: ["sh", "-c", script])
    monkeypatch.setattr(_unlock, "_require_qemu_running", lambda *_args: None)
    _unlock._await_boot_ok(spec, None, BootBudget(30, 0, 30, None))
    with pytest.raises(ProcessLookupError):
        os.kill(int(session.read_text()), 0)
