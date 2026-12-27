import hmac
import json
import pwd
import re
from dataclasses import dataclass, fields
from itertools import islice
from pathlib import Path

from lim import config
from lim.core import system, ui
from lim.core.errors import LimError
from lim.image.initramfs import keygen
from lim.image.initramfs.base import InitramfsBackend
from lim.image.initramfs.update import records
from lim.image.initramfs.update.options import BootUpdateOptions
from lim.image.initramfs.update.remote_target import forget_request, offline_pin_run
from lim.image.security import hostkeys, unlock
from lim.image.session import ImageSession

UNLOCK_COMMANDS = ("", "cryptroot-unlock")
CHECK_STATES = {True: "current", False: "outdated"}
KEY_FILE = config.REPOSITORY_PATH / "answer-key"
REQUEST_FILE = config.REPOSITORY_PATH / "request-token"
ANSWER = re.compile(r"lim:([0-9a-f]{64}):([0-9]{1,5}):")
MAX_MARKS = 1000
RUN_AGAIN = (
    "Run the same command again before that system reboots; it makes no new keys a second time if "
    "the update there was complete. If ssh then refuses a new host key, run it without --remote "
    "and with the disk plugged in here: that makes new keys and saves them."
)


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


def received_key() -> str:
    if not KEY_FILE.is_file():
        raise LimError("--running-system works only in the package that --remote sends.")
    return KEY_FILE.read_text()


def received_request() -> str:
    return REQUEST_FILE.read_text()


def _seal(key: str, text: str) -> str:
    return hmac.new(key.encode(), text.encode(), "sha256").hexdigest()


def answer(key: str, data: dict) -> None:
    text = json.dumps(data)
    print(f"lim:{_seal(key, text)}:{len(text)}:{text}", flush=True)


def answered(output: str, key: str) -> object:
    for match in islice(ANSWER.finditer(output), MAX_MARKS):
        text = output[match.end() : match.end() + int(match[2])]
        if hmac.compare_digest(match[1], _seal(key, text)):
            return json.loads(text)
    return None


def check_state(*, current: bool) -> dict[str, str]:
    return {"check": CHECK_STATES[current]}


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
    name, record = records.named(unlock_target, session.root_partition_uuid)
    system_keys = hostkeys.system_public_keys(root)
    if not system_keys:
        raise LimError(
            f"No sshd host key in {root / 'etc/ssh'}, so there is nothing to pin for {name}; "
            "boot the system once so sshd creates its host keys, then run this again."
        )
    entry = pwd.getpwnam(system.real_user())
    with hostkeys.trust_lock(entry):
        unlock.save(entry, name, record)
        unlock.pin_system(entry, name, system_keys)


def _possible_records(home: Path, luks_uuid: str) -> list[str]:
    paths = sorted(unlock.records_dir(home).glob("*.json"))
    saved = {path.stem: unlock.read_record(path) for path in paths}
    return [
        name
        for name, record in saved.items()
        if record is not None and record.get("luks_uuid") in (None, "", luks_uuid)
    ]


def pin_bound_system(luks_uuid: str, root: Path) -> None:
    name = records.bound(luks_uuid)
    entry = pwd.getpwnam(system.real_user())
    if name is not None:
        unlock.pin_system(entry, name, hostkeys.system_public_keys(root))
        return
    possible = _possible_records(Path(entry.pw_dir), luks_uuid)
    if possible:
        ui.warning(
            f"lim cannot tell which of the unlock records {', '.join(possible)}, if any, belongs "
            "to this disk, so it pinned no host key of the running system: if one of them does, "
            f"run {offline_pin_run('NAME')} with its name before the first --remote update, while "
            "the disk is still plugged in here."
        )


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
    forget_request(name)
    return True


def _refuse_overtaken(
    entry: pwd.struct_passwd, selected: tuple[str, dict], pins: list[str]
) -> None:
    home, (name, record) = Path(entry.pw_dir), selected
    saved = unlock.read_record(unlock.records_dir(home) / f"{name}.json")
    if saved != record or hostkeys.pins(hostkeys.known_hosts_path(home), name) != pins:
        raise LimError("another run changed them meanwhile, so this result may be the older one")


def register_or_fail(
    options: BootUpdateOptions, selected: tuple[str, dict], result: BootResult, pins: list[str]
) -> None:
    updated = f"The boot side of {selected[0]} is updated"
    entry = pwd.getpwnam(system.real_user())
    try:
        with hostkeys.trust_lock(entry):
            _refuse_overtaken(entry, selected, pins)
            recorded = register(options, selected, result)
    except (OSError, LimError) as exc:
        raise LimError(
            f"{updated}, but saving the unlock record or host key pin failed ({exc}). {RUN_AGAIN}"
        ) from exc
    if not recorded:
        raise LimError(
            f"{updated}, but no unlock target is known, so nothing was recorded or pinned; not "
            "offering a reboot."
        )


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
