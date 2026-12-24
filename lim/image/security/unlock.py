import json
import os
import pwd
import re
import shlex
from dataclasses import dataclass
from pathlib import Path

from lim.core import runner, statefile, ui
from lim.core.errors import LimError
from lim.image.security import hostkeys

RECORDS_SUBPATH = ".config/lim/unlocks"
HOSTNAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,252}")


@dataclass(frozen=True)
class PinKeys:
    initramfs: list[str]
    system: list[str]


def records_dir(home: Path | None = None) -> Path:
    return (home or Path.home()) / RECORDS_SUBPATH


def record_name(hostname: str) -> str:
    if hostname and not HOSTNAME.fullmatch(hostname):
        raise LimError(f"{hostname!r} is no valid hostname; refusing it as a file name.")
    return hostname or "device"  # nocheck: clean.default-value -- an empty /etc/hostname is allowed


def _names(directory: Path) -> set[str]:
    return {path.stem for path in directory.glob("*.json")}


def saved_as(directory: Path, name: str) -> str | None:
    # Exception: ssh ignores the case of a host alias, so pi would also trust the keys of PI.
    same = sorted(other for other in _names(directory) if other.casefold() == name.casefold())
    return name if name in same else next(iter(same), None)


def build_unlock_argv(target: str, key: str, unlock_command: str, alias: str) -> list[str]:
    ssh = [
        "ssh",
        "-o",
        f"HostKeyAlias={alias}",
        "-o",
        f"UserKnownHostsFile={hostkeys.known_hosts_path(Path.home())}",
        "-o",
        "GlobalKnownHostsFile=/dev/null",
        "-o",
        "StrictHostKeyChecking=yes",
    ]
    if key:
        ssh += ["-i", str(Path(key).expanduser())]
    if unlock_command:
        ssh += ["-t"]
    ssh += ["--", f"root@{target}"]
    if unlock_command:
        ssh += [unlock_command]
    if target.endswith(".onion"):
        return ["torsocks", *ssh]
    return ssh


def save_record(home: Path, uid: int, gid: int, name: str, record: dict) -> None:
    directory = records_dir(home)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}.json"
    statefile.write_atomic(path, json.dumps(record, indent=2) + "\n")
    try:
        for entry in (path, directory, directory.parent, directory.parent.parent):
            os.chown(entry, uid, gid)
    except OSError:
        pass


def save(entry: pwd.struct_passwd, name: str, record: dict) -> None:
    home = Path(entry.pw_dir)
    hostkeys.forget(entry, name, _names(records_dir(home)))
    save_record(home, entry.pw_uid, entry.pw_gid, name, record)


def _save(entry: pwd.struct_passwd, name: str, record: dict) -> None:
    save(entry, name, record)
    ui.info("Saved unlock target; run later with: lim --type remote-unlock")


def _pin(entry: pwd.struct_passwd, name: str, record: dict, host_keys: list[str]) -> None:
    if not host_keys:
        shares_the_keys_of_sshd = not record["unlock_command"]
        flags, effect = "--rotate-host-keys", ""
        if shares_the_keys_of_sshd:
            flags += " --rotate-system-host-keys"
            effect = " Its sshd uses the same ecdsa and rsa keys, which change for SSH clients too."
        ui.warning(
            f"No initramfs host key found for {name}; lim --type remote-unlock refuses it until "
            f"lim --type boot-update {flags} has made and pinned one.{effect}"
        )
        return
    alias = hostkeys.pin(entry, name, record["target"], record["key"], host_keys)
    ui.info(f"Pinned the initramfs host key as {alias} in ~/{hostkeys.SSH_CONFIG_SUBPATH}.")


def pin_system(entry: pwd.struct_passwd, name: str, system_keys: list[str]) -> None:
    if not system_keys:
        ui.warning(
            f"No sshd host key found for {name}; lim --type boot-update --remote refuses it "
            "until one is pinned."
        )
        return
    alias = hostkeys.system_host_key_alias(name)
    hostkeys.pin_known_hosts(entry, alias, system_keys)
    ui.info(f"Pinned the running system's sshd host key as {alias}.")


def _save_then_try_pin(entry: pwd.struct_passwd, name: str, record: dict, keys: PinKeys) -> None:
    _save(entry, name, record)
    try:
        _pin(entry, name, record, keys.initramfs)
    except OSError as exc:
        ui.warning(f"Could not pin the initramfs host key: {exc}")
    try:
        pin_system(entry, name, keys.system)
    except OSError as exc:
        ui.warning(f"Could not pin the running system's sshd host key: {exc}")


def save_and_pin(
    entry: pwd.struct_passwd, record: dict, keys: PinKeys, pubkey: Path, *, replace: bool
) -> bool:
    name = record_name(record["hostname"])
    try:
        with hostkeys.trust_lock(entry):
            directory = records_dir(Path(entry.pw_dir))
            saved = saved_as(directory, name)
            if saved is not None and not (replace and saved == name):
                ui.warning(
                    f"Another run saved the unlock record {directory / saved}.json during this "
                    "build; it was kept, and this device's record was neither saved nor pinned. "
                    "Give this device its own hostname to record it."
                )
                return False
            _save_then_try_pin(entry, name, record, keys)
    except OSError as exc:
        ui.warning(
            f"Could not save unlock record: {exc}; nothing pinned. Plug the disk in and run "
            f"lim --type boot-update --add-tor-unlock --unlock-target {name} "
            f"--authorized-key {shlex.quote(str(pubkey))} to record and pin it."
        )
        return False
    return True


def store_and_pin(entry: pwd.struct_passwd, name: str, record: dict, keys: PinKeys) -> None:
    directory = records_dir(Path(entry.pw_dir))
    with hostkeys.trust_lock(entry):
        saved = saved_as(directory, name)
        if saved not in (None, name):
            raise LimError(
                f"{directory / saved}.json differs from {name} only in case, and ssh would trust "
                "the host keys of both; give this device its own hostname."
            )
        disk_record(directory / f"{name}.json", record["luks_uuid"])
        _save(entry, name, record)
        _pin(entry, name, record, keys.initramfs)
        pin_system(entry, name, keys.system)


def read_record(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def disk_record(path: Path, luks_uuid: str) -> dict:
    record = read_record(path) or {}
    bound = record.get("luks_uuid")
    if bound and bound != luks_uuid:
        raise LimError(
            f"{path} belongs to the disk with LUKS UUID {bound}, not {luks_uuid}; "
            "give this image its own hostname to keep both disks unlockable; moving that "
            "record away instead retires the other disk's pinned unlock alias."
        )
    return {**record, "luks_uuid": luks_uuid}


def _load_records() -> list[tuple[str, dict]]:
    directory = records_dir()
    if not directory.is_dir():
        return []
    loaded = ((path.stem, read_record(path)) for path in sorted(directory.glob("*.json")))
    return [(name, record) for name, record in loaded if record is not None]


def _select_record() -> tuple[str, dict] | None:
    records = _load_records()
    if not records:
        return None
    ui.info("Saved unlock targets:")
    for index, (name, record) in enumerate(records, 1):
        ui.info(f"  {index}) {name} -> {record.get('target')}")
    answer = ui.ask("Pick a number, or Enter for manual entry:")
    if answer.isdigit() and 1 <= int(answer) <= len(records):
        return records[int(answer) - 1]
    return None


def remote_unlock() -> None:
    selected = _select_record()
    if selected:
        name, record = selected
        target = (
            ui.ask(f"Address to reach it directly (Enter for {record['target']}):")
            or record["target"]
        )
        key = record.get("key", "")
        unlock_command = record.get("unlock_command", "")
    else:
        target = ui.ask("Onion address or host/IP to unlock:")
        if not target:
            raise LimError("No target given.")
        name = target
        key = ui.ask("Path to the SSH private key (empty for ssh defaults):")
        unlock_command = (
            "cryptroot-unlock"
            if ui.confirm("Debian / Raspberry Pi OS target (run cryptroot-unlock)?")
            else ""
        )
    if target.endswith(".onion"):
        ui.info("Routing through Tor (torsocks); a local tor must be running.")
    alias = hostkeys.host_key_alias(name)
    known_hosts = hostkeys.known_hosts_path(Path.home())
    if not hostkeys.is_pinned(known_hosts, alias):
        raise LimError(
            f"No host key is pinned for {name}: pick its saved entry and type the "
            "address there, so the key pinned at build time is checked."
        )
    runner.run(build_unlock_argv(target, key, unlock_command, alias), check=False)
