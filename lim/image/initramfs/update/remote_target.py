import contextlib
import hashlib
import json
import pwd
import re
import secrets
import shlex
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from lim.core import statefile, system, ui
from lim.core.errors import LimError
from lim.image.initramfs import keygen
from lim.image.initramfs.update import files
from lim.image.initramfs.update.options import (
    BootUpdateMode,
    BootUpdateOptions,
    forward_flags,
)
from lim.image.security import hostkeys, unlock

USER = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,31}")
ADDRESS = re.compile(r"[A-Za-z0-9][A-Za-z0-9.:-]{0,252}")
ALIVE_SECONDS = 30
ALIVE_MISSES = 2
CONNECT_SECONDS = 90
KEPT_RESULT_PATH = Path("var/lib/lim/boot-update-result.json")
NAME_MAX = 255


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
    address = unlock.without_end_dot(mode.address)
    return unlock.record_name(mode.remote), address, mode.remote_user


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


def _file_name(prefix: str, name: str, suffix: str) -> str:
    whole = f"{prefix}{name}{suffix}"
    if len(whole) <= NAME_MAX:
        return whole
    return f"{prefix}.{hashlib.sha256(name.encode()).hexdigest()}{suffix}"


def _pending_path(entry: pwd.struct_passwd, name: str) -> Path:
    return unlock.records_dir(Path(entry.pw_dir)) / _file_name("", name, ".pending")


@contextlib.contextmanager
def only_run(name: str, *, check: bool) -> Iterator[None]:
    if check:
        yield
        return
    entry = pwd.getpwnam(system.real_user())
    folder = unlock.records_dir(Path(entry.pw_dir)).parent
    lock_path = folder / _file_name("update-", name, ".lock")
    busy = (
        f"Another lim run on this machine updates {name} right now. Wait until it has ended, "
        "then start again."
    )
    with statefile.only_run(lock_path, entry, busy):
        yield


def request_token(name: str, options: BootUpdateOptions) -> str:
    if options.check or not options.rotates():
        return secrets.token_hex(16)
    entry = pwd.getpwnam(system.real_user())
    asked = [forward_flags(options, ""), [files.public_key(key) for key in options.authorized_keys]]
    fingerprint = hashlib.sha256(json.dumps(asked).encode()).hexdigest()
    path = _pending_path(entry, name)
    with hostkeys.trust_lock(entry):
        pending = unlock.read_record(path) or {}
        token = pending.get(fingerprint) or secrets.token_hex(16)
        statefile.write_atomic(path, json.dumps({**pending, fingerprint: token}))
    return token


def forget_request(name: str) -> None:
    entry = pwd.getpwnam(system.real_user())
    path = _pending_path(entry, name)
    try:
        with hostkeys.trust_lock(entry):
            path.unlink(missing_ok=True)
    except OSError as exc:
        ui.warning(
            f"Could not remove {path}: {exc}. Delete it, or the next run of this command makes no "
            "new keys."
        )


def keep_result(root: Path, token: str, result: dict) -> None:
    path = root / KEPT_RESULT_PATH
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        statefile.write_atomic(path, json.dumps({"request": token, "result": result}))
    except OSError as exc:
        ui.warning(
            f"Could not keep the result on this system: {exc}. If it does not arrive, the next "
            "run makes new keys again."
        )


def _kept_result(root: Path, token: str) -> dict | None:
    stored = unlock.read_record(root / KEPT_RESULT_PATH)
    if not isinstance(stored, dict) or stored.get("request") != token:
        return None
    result = stored.get("result")
    return result if isinstance(result, dict) else None


def still_to_do(
    options: BootUpdateOptions, root: Path, token: str, result_now: Callable[[str], dict]
) -> BootUpdateOptions:
    kept = _kept_result(root, token) if options.rotates() else None
    if kept is None:
        return options
    hostname = root / keygen.ONION_STAGING_DIR / "hostname"
    onion = hostname.read_text().strip() if kept.get("onion") and hostname.is_file() else ""
    if result_now(onion) != kept:
        ui.warning("The keys changed since the run whose result got lost, so new ones are made.")
        return options
    ui.warning(
        "An earlier run of this command made its new keys already, but its result did not arrive, "
        "so this run keeps those keys. Run the command once more if you want new ones."
    )
    return options.without_rotations()


def _unasked(command: list[str]) -> list[str]:
    return ["sudo", "-n", *command[1:]] if command[0] == "sudo" else command


def ssh_argv(connection: Connection, command: list[str], *, tty: bool) -> list[str]:
    ssh = [
        "ssh",
        *hostkeys.pinned_options(connection.alias(), connection.known_hosts),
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
    if unlock.over_tor(connection.address):
        return ["torsocks", *ssh]
    return ssh
