import re
import shlex
from dataclasses import dataclass
from pathlib import Path

from lim.core import ui
from lim.core.errors import LimError
from lim.image.initramfs.update.options import BootUpdateMode
from lim.image.security import hostkeys, unlock

USER = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,31}")
ADDRESS = re.compile(r"[A-Za-z0-9][A-Za-z0-9.:-]{0,252}")
ALIVE_SECONDS = 30
ALIVE_MISSES = 3
CONNECT_SECONDS = 90


@dataclass(frozen=True)
class Connection:
    name: str
    address: str
    user: str
    known_hosts: Path
    pins: list[str]

    def alias(self) -> str:
        return hostkeys.system_host_key_alias(self.name)


def offline_pin_run(name: str) -> str:
    return f"lim --type boot-update --unlock-target {name}"


def _required(mode: BootUpdateMode) -> tuple[str, str, str]:
    if not mode.remote:
        raise LimError("--address and --remote-user need --remote NAME.")
    if not mode.address:
        raise LimError("--remote needs --address HOST, the address the running system answers on.")
    if not mode.remote_user:
        raise LimError("--remote needs --remote-user USER, an SSH login with sudo on it.")
    if not ADDRESS.fullmatch(mode.address):
        raise LimError(f"--address {mode.address!r} is no host name or IP address.")
    if not USER.fullmatch(mode.remote_user):
        raise LimError(f"--remote-user {mode.remote_user!r} is no user name.")
    return unlock.record_name(mode.remote), mode.address, mode.remote_user


def select_record(home: Path, name: str) -> dict:
    directory = unlock.records_dir(home)
    saved = sorted(path.stem for path in directory.glob("*.json"))
    if name not in saved:
        raise LimError(f"No saved unlock record is named {name!r}; saved records: {saved}.")
    record = unlock.read_record(directory / f"{name}.json")
    if record is None:
        raise LimError(f"The unlock record {directory / name}.json is unreadable.")
    return record


def refuse_unpinned(connection: Connection, record: dict) -> None:
    if not hostkeys.is_pinned(connection.known_hosts, connection.alias()):
        raise LimError(
            f"No sshd host key of the running system is pinned as {connection.alias()}; lim "
            "never trusts a key on first use. Plug its disk in and run "
            f"{offline_pin_run(connection.name)} once to pin it."
        )
    for key in ("luks_uuid", "target"):
        if not record.get(key):
            raise LimError(
                f"The unlock record {connection.name} lacks the key {key!r}. Plug its disk in "
                f"and run {offline_pin_run(connection.name)} once to bind it."
            )


def connect(mode: BootUpdateMode, home: Path) -> tuple[Connection, dict]:
    name, address, user = _required(mode)
    record = select_record(home, name)
    known_hosts = hostkeys.known_hosts_path(home)
    pins = hostkeys.pins(known_hosts, name)
    connection = Connection(name, address, user, known_hosts, pins)
    refuse_unpinned(connection, record)
    return connection, record


def _unasked(command: list[str]) -> list[str]:
    return ["sudo", "-n", *command[1:]] if command[0] == "sudo" else command


def ssh_argv(connection: Connection, command: list[str], *, tty: bool) -> list[str]:
    ssh = [
        "ssh",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        f"HostKeyAlias={connection.alias()}",
        "-o",
        f"UserKnownHostsFile={connection.known_hosts}",
        "-o",
        "GlobalKnownHostsFile=/dev/null",
        "-o",
        "UpdateHostKeys=no",
        "-o",
        f"ConnectTimeout={CONNECT_SECONDS}",
        "-o",
        f"ServerAliveInterval={ALIVE_SECONDS}",
        "-o",
        f"ServerAliveCountMax={ALIVE_MISSES}",
    ]
    words = [shlex.quote(word) for word in command]
    if tty:
        ssh.append("-tt")
    if tty and not ui.at_a_terminal():
        ssh.append("-n")
        words = [*_unasked(words), "</dev/null"]
    ssh += ["--", f"{connection.user}@{connection.address}", *words]
    if connection.address.endswith(".onion"):
        return ["torsocks", *ssh]
    return ssh
