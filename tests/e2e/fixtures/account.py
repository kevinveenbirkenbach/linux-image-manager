import contextlib
import os
import secrets
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

from tests.e2e._dialog import MAIN_PATH, Outcome, Step, run_dialog

ACCOUNT_PREFIX = "lim-e2e-"
HOME_BASE = Path("/home")


def root_prefix() -> list[str]:
    return [] if os.geteuid() == 0 else ["sudo", "-n"]


def sudo(argv: list[str], stdin: bytes | None) -> str:
    done = subprocess.run([*root_prefix(), *argv], input=stdin, capture_output=True, check=True)
    return done.stdout.decode().strip()


@contextlib.contextmanager
def throwaway() -> Iterator[str]:
    name = f"{ACCOUNT_PREFIX}{secrets.token_hex(4)}"
    home = HOME_BASE / name
    sudo(["useradd", "--system", "--create-home", "--home-dir", str(home), name], None)
    try:
        yield name
    finally:
        sudo(["userdel", "--remove", name], None)


def python_argv(user: str, env: dict[str, str], command: list[str]) -> list[str]:
    assignments = {
        **env,
        "SUDO_USER": user,
        "HOME": str(HOME_BASE / user),
        "TMPDIR": tempfile.gettempdir(),
    }
    return [
        *root_prefix(),
        "env",
        *(f"{key}={value}" for key, value in assignments.items()),
        sys.executable,
        *command,
    ]


def run_python_as(
    user: str, command: list[str], *, steps: list[Step], env: dict[str, str], timeout: float
) -> Outcome:
    return run_dialog(
        python_argv(user, env, command), steps=steps, env={"PATH": env["PATH"]}, timeout=timeout
    )


def run_lim_as(
    user: str, arguments: list[str], *, steps: list[Step], env: dict[str, str], timeout: float
) -> Outcome:
    return run_python_as(user, [str(MAIN_PATH), *arguments], steps=steps, env=env, timeout=timeout)
