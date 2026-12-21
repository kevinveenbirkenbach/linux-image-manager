import json
import pwd
from dataclasses import dataclass, fields
from pathlib import Path

from lim.core import system, ui
from lim.core.errors import LimError
from lim.image.initramfs import keygen
from lim.image.initramfs.base import InitramfsBackend
from lim.image.initramfs.update import records
from lim.image.initramfs.update.options import BootUpdateOptions
from lim.image.security import hostkeys, unlock
from lim.image.session import ImageSession

UNLOCK_COMMANDS = ("", "cryptroot-unlock")
CHECK_STATES = {True: "current", False: "outdated"}


@dataclass(frozen=True)
class BootResult:
    onion: str
    unlock_command: str
    host_keys: list[str]
    system_host_keys: list[str]


def result_of(backend: InitramfsBackend, root: Path, onion: str) -> BootResult:
    return BootResult(
        onion=onion,
        unlock_command=backend.unlock_command(),
        host_keys=backend.host_public_keys(root),
        system_host_keys=hostkeys.system_public_keys(root),
    )


def _text(name: str, value: object) -> str:
    if not isinstance(value, str) or not value.isprintable():
        raise LimError(f"The boot update result key {name!r} is no single-line text: {value!r}.")
    return value


def _keys(name: str, value: object) -> list[str]:
    if not isinstance(value, list):
        raise LimError(f"The boot update result key {name!r} is no list: {value!r}.")
    return [_text(name, key) for key in value]


def result_from(data: object) -> BootResult:
    if not isinstance(data, dict):
        raise LimError(f"The boot update result is no JSON object: {data!r}.")
    for field in fields(BootResult):
        if field.name not in data:
            raise LimError(f"The boot update result misses the key {field.name!r}.")
    onion = _text("onion", data["onion"])
    if onion and not keygen.ONION_ADDRESS.fullmatch(onion):
        raise LimError(
            f"The boot update result names no onion address: {onion!r}; "
            "refusing to write it into the SSH config."
        )
    unlock_command = _text("unlock_command", data["unlock_command"])
    if unlock_command not in UNLOCK_COMMANDS:
        raise LimError(
            f"The boot update result names an unknown unlock command: {unlock_command!r}; "
            "refusing to record it."
        )
    return BootResult(
        onion=onion,
        unlock_command=unlock_command,
        host_keys=_keys("host_keys", data["host_keys"]),
        system_host_keys=_keys("system_host_keys", data["system_host_keys"]),
    )


def check_marker(*, current: bool) -> str:
    return json.dumps({"check": CHECK_STATES[current]})


def check_current_from(data: object) -> bool:
    if (
        not isinstance(data, dict)
        or set(data) != {"check"}
        or data["check"] not in CHECK_STATES.values()
    ):
        raise LimError(f"The boot file check result is no completion marker: {data!r}.")
    return data["check"] == CHECK_STATES[True]


def hostname_of(root: Path) -> str:
    path = root / "etc/hostname"
    return path.read_text().strip() if path.is_file() else ""


def pin_only(unlock_target: str, session: ImageSession) -> None:
    root = session.root_mount_path
    name, record = records.select(unlock_target, session.root_partition_uuid, hostname_of(root))
    system_keys = hostkeys.system_public_keys(root)
    if not system_keys:
        raise LimError(
            f"No sshd host key in {root / 'etc/ssh'}, so there is nothing to pin for {name}; "
            "boot the system once so sshd creates its host keys, then run this again."
        )
    entry = pwd.getpwnam(system.real_user())
    with hostkeys.trust_lock(entry):
        unlock.save_record(Path(entry.pw_dir), entry.pw_uid, entry.pw_gid, name, record)
        unlock.pin_system(entry, name, system_keys)


def pin_bound_system(luks_uuid: str, root: Path) -> None:
    name = records.bound(luks_uuid)
    if name is not None:
        entry = pwd.getpwnam(system.real_user())
        unlock.pin_system(entry, name, hostkeys.system_public_keys(root))


def _identity(options: BootUpdateOptions, record: dict) -> str:
    if options.authorized_keys and (options.replace_authorized_keys or not record.get("key")):
        return str(options.authorized_keys[0]).removesuffix(".pub")
    return record.get("key", "")


def register(options: BootUpdateOptions, selected: tuple[str, dict], result: BootResult) -> bool:
    entry = pwd.getpwnam(system.real_user())
    name, record = selected
    target = result.onion or record.get("target", "")
    if not target:
        ui.warning(f"No unlock target is known for {name}; nothing to record or pin.")
        return False
    record.update(
        target=target,
        key=_identity(options, record),
        unlock_command=result.unlock_command,
    )
    keys = unlock.PinKeys(result.host_keys, result.system_host_keys)
    unlock.store_and_pin(entry, name, record, keys)
    return True


def record_result(
    options: BootUpdateOptions,
    session: ImageSession,
    backend: InitramfsBackend,
    onion: str,
    selected: tuple[str, dict] | None,
) -> None:
    root = session.root_mount_path
    if selected is not None:
        register(options, selected, result_of(backend, root, onion))
    else:
        pin_bound_system(session.root_partition_uuid, root)
