import os
import shlex
import shutil
import subprocess
from typing import IO

from lim.core import system, ui
from lim.core.errors import LimError

COMMAND_NOT_FOUND = 127
SSH_FAILED = 255
CHUNK_BYTES = 4096
UDEV_SECONDS = 30


def opened(descriptor: int) -> str:
    return f"/proc/{os.getpid()}/fd/{descriptor}"


def _with_sudo(cmd: list[str], *, sudo: bool) -> list[str]:
    parts = [str(part) for part in cmd]
    if sudo and os.geteuid() != 0:
        return ["sudo", *parts]
    return parts


def _not_found_message(cmd: list[str]) -> str:
    return f"Command not found: {cmd[0]}. Install it on this machine, then start again."


def _failed_message(cmd: list[str], returncode: int) -> str:
    return f"Command failed with code {returncode}: {shlex.join(cmd)}"


def run(
    cmd: list[str],
    *,
    sudo: bool = False,
    input_text: str | None = None,
    check: bool = True,  # nocheck: clean.default-value -- callers opt out via check=False
    error_msg: str | None = None,
) -> subprocess.CompletedProcess:
    cmd = _with_sudo(cmd, sudo=sudo)
    ui.command(shlex.join(cmd))
    try:
        with system.finish_first():
            result = subprocess.run(cmd, input=input_text, text=True, check=False)
    except FileNotFoundError:
        if check:
            raise LimError(_not_found_message(cmd)) from None
        ui.warning(_not_found_message(cmd))
        return subprocess.CompletedProcess(cmd, COMMAND_NOT_FOUND)
    if check and result.returncode != 0:
        raise LimError(error_msg or _failed_message(cmd, result.returncode))
    return result


def run_at_most(seconds: float, cmd: list[str], *, sudo: bool) -> None:
    cmd = _with_sudo(cmd, sudo=sudo)
    ui.info(f"Running for at most {seconds} seconds: {shlex.join(cmd)}")
    try:
        subprocess.run(cmd, check=False, timeout=seconds)
    except (OSError, subprocess.TimeoutExpired) as exc:
        ui.warning(str(exc))


def output(
    cmd: list[str],
    *,
    sudo: bool = False,
    check: bool = True,  # nocheck: clean.default-value -- callers opt out via check=False
    error_msg: str | None = None,
) -> str:
    cmd = _with_sudo(cmd, sudo=sudo)
    try:
        result = subprocess.run(cmd, text=True, capture_output=True, check=False)
    except FileNotFoundError:
        if check:
            raise LimError(_not_found_message(cmd)) from None
        ui.warning(_not_found_message(cmd))
        return ""
    if check and result.returncode != 0:
        raise LimError(
            error_msg
            or _failed_message(cmd, result.returncode)
            + (f"\n{result.stderr.strip()}" if result.stderr else "")
        )
    return result.stdout.strip()


def succeeds(cmd: list[str], *, sudo: bool = False) -> bool:
    cmd = _with_sudo(cmd, sudo=sudo)
    try:
        return subprocess.run(cmd, capture_output=True, check=False).returncode == 0
    except FileNotFoundError:
        ui.warning(_not_found_message(cmd))
        return False


def stream(cmd: list[str], *, with_errors: bool) -> tuple[int, str]:
    ui.command(shlex.join(cmd))
    try:
        process = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT if with_errors else None
        )
    except FileNotFoundError:
        raise LimError(_not_found_message(cmd)) from None
    chunks = []
    for chunk in iter(lambda: process.stdout.read1(CHUNK_BYTES), b""):
        chunks.append(chunk)
        ui.pass_on(chunk)
    return process.wait(), b"".join(chunks).decode(errors="replace")


def _close(stream: IO[bytes] | None) -> None:
    if stream is not None:
        stream.close()


def _kill(processes: list[subprocess.Popen]) -> None:
    for process in processes:
        process.kill()
        process.wait()


def _spawn(prepared: list[list[str]]) -> list[subprocess.Popen]:
    processes: list[subprocess.Popen] = []
    previous_stdout = None
    try:
        for index, cmd in enumerate(prepared):
            last = index == len(prepared) - 1
            process = subprocess.Popen(
                cmd,
                stdin=previous_stdout,
                stdout=None if last else subprocess.PIPE,
            )
            _close(previous_stdout)
            previous_stdout = process.stdout
            processes.append(process)
    except FileNotFoundError as exc:
        _close(previous_stdout)
        _kill(processes)
        raise LimError(_not_found_message([exc.filename])) from None
    return processes


def pipeline(
    *cmds: list[str],
    sudo_last: bool = False,
    error_msg: str | None = None,
) -> None:
    prepared = [
        _with_sudo(cmd, sudo=sudo_last and index == len(cmds) - 1) for index, cmd in enumerate(cmds)
    ]
    pretty = " | ".join(shlex.join(cmd) for cmd in prepared)
    ui.command(pretty)
    with system.finish_first():
        processes = _spawn(prepared)
        for process in processes:
            process.wait()
    if any(process.returncode != 0 for process in processes):
        failure = f"Pipeline failed: {pretty}"
        raise LimError(error_msg or failure)


def sync_disks() -> None:
    run(["sync"])


def wait_for_partitions() -> None:
    if shutil.which("udevadm"):
        run(["udevadm", "settle", f"--timeout={UDEV_SECONDS}"], sudo=True, check=False)
