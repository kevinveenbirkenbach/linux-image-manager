import os
import signal
import subprocess
import sys
import threading
import time

import pytest

from lim.core import runner, system, ui
from lim.core.errors import LimError
from tests.unit.image.initramfs.boot_update_image import signal_after, stop_handlers

MISSING = "lim-definitely-missing-binary-x"


class TestMissingBinaries:
    def test_run_raises_lim_error(self):
        with pytest.raises(LimError, match="Command not found"):
            runner.run([MISSING])

    def test_run_tolerates_when_check_is_false(self):
        result = runner.run([MISSING], check=False)
        assert result.returncode == runner.COMMAND_NOT_FOUND

    def test_output_raises_lim_error(self):
        with pytest.raises(LimError, match="Command not found"):
            runner.output([MISSING])

    def test_output_tolerates_when_check_is_false(self):
        assert runner.output([MISSING], check=False) == ""

    def test_succeeds_returns_false(self):
        assert runner.succeeds([MISSING]) is False

    def test_tolerated_paths_emit_a_warning(self, monkeypatch):
        warnings = []
        monkeypatch.setattr(ui, "warning", warnings.append)
        runner.run([MISSING], check=False)
        runner.output([MISSING], check=False)
        runner.succeeds([MISSING])
        assert len(warnings) == 3
        assert all("Command not found" in text for text in warnings)

    def test_pipeline_raises_lim_error(self):
        with pytest.raises(LimError, match="Command not found"):
            runner.pipeline(["echo", "x"], [MISSING])

    def test_pipeline_raises_when_first_member_is_missing(self):
        with pytest.raises(LimError, match=f"Command not found: {MISSING}"):
            runner.pipeline([MISSING], ["cat"])

    def test_pipeline_reaps_started_members(self, monkeypatch):
        spawned = []
        original_popen = subprocess.Popen

        def spying_popen(*args, **kwargs):
            process = original_popen(*args, **kwargs)
            spawned.append(process)
            return process

        monkeypatch.setattr(subprocess, "Popen", spying_popen)
        with pytest.raises(LimError, match="Command not found"):
            runner.pipeline(["sleep", "60"], [MISSING])
        assert len(spawned) == 1
        assert spawned[0].poll() is not None
        assert spawned[0].stdout.closed

    def test_run_prefers_explicit_error_message(self):
        with pytest.raises(LimError, match="custom message"):
            runner.run([MISSING], error_msg="custom message")

    def test_output_prefers_explicit_error_message(self):
        with pytest.raises(LimError, match="custom message"):
            runner.output([MISSING], error_msg="custom message")


@pytest.mark.usefixtures("quiet_signals")
class TestStopSignal:
    @staticmethod
    def _sleep_through_a_termination():
        threading.Timer(0.1, os.kill, (os.getpid(), signal.SIGTERM)).start()
        return runner.run(["sleep", "0.5"])

    def test_the_running_command_ends_before_lim_stops(self):
        started = time.monotonic()
        with system.on_stop(system.interrupt), pytest.raises(KeyboardInterrupt):
            self._sleep_through_a_termination()
        assert time.monotonic() - started >= 0.5

    def test_a_running_pipeline_ends_before_lim_stops(self):
        started = time.monotonic()
        threading.Timer(0.1, os.kill, (os.getpid(), signal.SIGTERM)).start()
        with system.on_stop(system.interrupt), pytest.raises(KeyboardInterrupt):
            runner.pipeline(["sleep", "0.5"], ["cat"])
        assert time.monotonic() - started >= 0.5

    def test_a_command_of_the_rollback_does_not_end_it(self):
        with system.on_stop(system.interrupt):
            try:
                runner.run(["false"])
            except LimError:
                undo = self._sleep_through_a_termination()
        assert undo.returncode == 0

    def test_a_command_of_an_unstoppable_step_outlives_the_signal_too(self):
        ends_itself = "import os, signal; os.kill(os.getpid(), signal.SIGTERM)"
        command = [sys.executable, "-c", ends_itself]
        assert runner.run(command, check=False).returncode == -signal.SIGTERM
        with system.unstoppable():
            assert runner.run(command).returncode == 0

    def test_a_stop_between_two_handlers_takes_the_first_back(self, monkeypatch):
        before = stop_handlers()
        with monkeypatch.context() as patched:
            signal_after(patched, signal, "signal", signal.SIGHUP)
            with pytest.raises(KeyboardInterrupt), system.on_stop(system.interrupt):
                pass
        assert stop_handlers() == before


@pytest.mark.parametrize("command", [[MISSING], ["sleep", "20"]], ids=["missing", "hanging"])
def test_run_at_most_warns_and_goes_on(monkeypatch, command):
    warnings = []
    monkeypatch.setattr(ui, "warning", warnings.append)
    runner.run_at_most(0.2, command, sudo=False)
    assert [command[0] in text for text in warnings] == [True]


class TestHappyPath:
    def test_run_returns_completed_process(self):
        assert runner.run(["true"]).returncode == 0

    def test_run_raises_on_nonzero_exit(self):
        with pytest.raises(LimError, match="Command failed with code 1"):
            runner.run(["false"])

    def test_output_returns_stripped_stdout(self):
        assert runner.output(["echo", "hello"]) == "hello"

    def test_succeeds_reflects_exit_code(self):
        assert runner.succeeds(["true"]) is True
        assert runner.succeeds(["false"]) is False

    def test_pipeline_runs_and_checks_every_member(self):
        runner.pipeline(["echo", "x"], ["cat"])
        with pytest.raises(LimError, match="Pipeline failed"):
            runner.pipeline(["false"], ["cat"])
