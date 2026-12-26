import contextlib
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
MAIN_PATH = REPO_ROOT / "main.py"
LAST_QUESTION = "That was the last question"
POLL_SECONDS = 0.05
READ_CHUNK = 4096


@dataclass(frozen=True)
class Step:
    marker: str
    reply: str = field(repr=False)


@dataclass(frozen=True)
class Outcome:
    returncode: int
    output: str


class _Transcript:
    def __init__(self, fd: int) -> None:
        self._fd = fd
        self._data = bytearray()
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._pump, daemon=True)
        self._thread.start()

    def _pump(self) -> None:
        while chunk := os.read(self._fd, READ_CHUNK):
            with self._lock:
                self._data.extend(chunk)

    def text(self) -> str:
        with self._lock:
            return self._data.decode(errors="replace")

    def finish(self, timeout: float) -> str:
        self._thread.join(timeout)
        return self.text()


def _await_marker(
    process: subprocess.Popen,
    transcript: _Transcript,
    step: Step,
    offset: int,
    deadline: float,
) -> int:
    while time.monotonic() < deadline:
        position = transcript.text().find(step.marker, offset)
        if position >= 0:
            return position + len(step.marker)
        if process.poll() is not None:
            break
        time.sleep(POLL_SECONDS)
    raise AssertionError(f"lim never printed {step.marker!r}:\n{transcript.finish(1)}")


def _answer(process: subprocess.Popen, transcript: _Transcript, step: Step) -> None:
    try:
        process.stdin.write(f"{step.reply}\n".encode())
        process.stdin.flush()
    except BrokenPipeError:
        told = transcript.finish(1)
        raise AssertionError(f"lim did not read the answer to {step.marker!r}:\n{told}") from None


def _exit_code(process: subprocess.Popen, transcript: _Transcript, deadline: float) -> int:
    try:
        return process.wait(max(deadline - time.monotonic(), 1))
    except subprocess.TimeoutExpired:
        raise AssertionError(f"lim did not end in time:\n{transcript.text()}") from None


def run_lim(
    arguments: list[str],
    *,
    main_path: Path,
    steps: list[Step],
    env: dict[str, str],
    timeout: float,
) -> Outcome:
    return run_dialog(
        [sys.executable, str(main_path), *arguments], steps=steps, env=env, timeout=timeout
    )


def run_dialog(
    argv: list[str],
    *,
    steps: list[Step],
    env: dict[str, str],
    timeout: float,
) -> Outcome:
    process = subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
        start_new_session=True,
    )
    transcript = _Transcript(process.stdout.fileno())
    deadline = time.monotonic() + timeout
    offset = 0
    try:
        for step in steps:
            offset = _await_marker(process, transcript, step, offset, deadline)
            _answer(process, transcript, step)
        process.stdin.close()
        returncode = _exit_code(process, transcript, deadline)
    except BaseException:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        raise
    output = transcript.finish(timeout)
    process.stdout.close()
    assert "[QUESTION]" not in output.partition(LAST_QUESTION)[2], output
    return Outcome(returncode, output)
