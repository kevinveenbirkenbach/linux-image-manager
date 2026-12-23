import os
import pwd
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from lim import cli
from lim.core import ui
from lim.image.initramfs.update import remote, remote_target
from lim.image.initramfs.update.remote_target import Connection
from lim.image.security import hostkeys, unlock

SSH_TIMEOUT = 120


@dataclass(frozen=True)
class Operator:
    home: Path
    owner: pwd.struct_passwd


def operator(home: Path, monkeypatch: pytest.MonkeyPatch) -> Operator:
    home.mkdir(parents=True, exist_ok=True)
    owner = pwd.struct_passwd(("op", "x", os.getuid(), os.getgid(), "", str(home), "/bin/sh"))
    monkeypatch.setattr(pwd, "getpwnam", lambda _name: owner)
    monkeypatch.setenv("HOME", str(home))
    return Operator(home, owner)


def save_record(op: Operator, name: str, record: dict) -> None:
    unlock.save_record(op.home, op.owner.pw_uid, op.owner.pw_gid, name, record)


def pin_system(op: Operator, name: str, image_root: Path) -> None:
    unlock.pin_system(op.owner, name, hostkeys.system_public_keys(image_root))


def connection(op: Operator, name: str, address: str, user: str) -> Connection:
    known_hosts = hostkeys.known_hosts_path(op.home)
    return Connection(name, address, user, known_hosts, hostkeys.pins(known_hosts, name))


def login_options(identity: Path) -> list[str]:
    return [
        *("-F", "/dev/null", "-i", str(identity)),
        *("-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes"),
        *("-o", "GlobalKnownHostsFile=/dev/null"),
    ]


def with_options(argv: list[str], options: list[str]) -> list[str]:
    at = argv.index("ssh") + 1
    return [*argv[:at], *options, *argv[at:]]


def route_ssh(monkeypatch: pytest.MonkeyPatch, options: list[str]) -> None:
    lim_argv = remote.ssh_argv

    def routed(target: Connection, command: list[str], *, tty: bool) -> list[str]:
        return with_options(lim_argv(target, command, tty=tty), options)

    monkeypatch.setattr(remote, "ssh_argv", routed)


def target_run(
    target: Connection, options: list[str], command: list[str]
) -> subprocess.CompletedProcess:
    argv = with_options(remote_target.ssh_argv(target, command, tty=False), options)
    return subprocess.run(argv, capture_output=True, text=True, timeout=SSH_TIMEOUT, check=False)


def target_output(target: Connection, options: list[str], command: list[str]) -> str:
    done = target_run(target, options, command)
    if done.returncode != 0:
        raise AssertionError(f"{command} failed on {target.address}: {done.stderr}")
    return done.stdout


def script_prompts(monkeypatch: pytest.MonkeyPatch, reply: str) -> list[str]:
    prompts: list[str] = []

    def ask(prompt: str) -> str:
        prompts.append(prompt)
        return reply

    monkeypatch.setattr(ui, "ask", ask)
    return prompts


def remote_argv(target: Connection, flags: list[str]) -> list[str]:
    return [
        *("--type", "boot-update", "--auto-confirm", "--remote", target.name),
        *("--address", target.address, "--remote-user", target.user),
        *flags,
    ]


def run_lim(arguments: list[str]) -> int:
    try:
        cli.main(arguments)
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else int(code is not None)
    return 0
