import contextlib
import ipaddress
import re
from dataclasses import dataclass
from pathlib import Path

from lim.core import runner, system, ui
from lim.core.errors import LimError
from lim.image.security import hostkeys, unlock

DEBIAN_COMMAND = "cryptroot-unlock"
DEBIAN_SUCCESS = "set up successfully"
ARCH_OPENED = 1
ARCH_GOES_ON = "killall:"
ARCH_PROMPT = re.compile(r"passphrase for .*:")
ANY_PROMPT = re.compile(rf"{ARCH_PROMPT.pattern}|unlock disk .*:")
NOTHING_SAVED = (
    "No device is saved for your user on this machine. guided saves one when it writes an image."
)
TO_THE_OTHER_MACHINE = "Run lim on the machine that wrote the image, as the same user."
TO_THE_LIST = (
    "If the device is in the list, start again, pick it by its number and type the address there. "
    "Otherwise run lim on the machine that wrote its image, as the same user."
)
TO_A_NEW_KEY = "Plug its disk into this machine and run: lim --type boot-update --rotate-host-keys"


@dataclass(frozen=True)
class _Device:
    name: str
    address: str
    key: str
    unlock_command: str


def _identity(key: str) -> list[str]:
    if not key:
        return []
    path = Path(key).expanduser()
    try:
        path.stat()
    except OSError as exc:
        ui.warning(
            f"lim leaves out the saved SSH key {path}: {exc.strerror}. ssh tries your usual keys."
        )
        return []
    return ["-o", f"IdentityFile={hostkeys.quoted(path)}"]


def build_unlock_argv(target: str, key: str, unlock_command: str, alias: str) -> list[str]:
    ssh = ["ssh", *hostkeys.pinned_options(alias, hostkeys.known_hosts_path(Path.home()))]
    ssh += _identity(key)
    if unlock_command:
        ssh += ["-t"]
    ssh += ["--", f"root@{target}"]
    if unlock_command:
        ssh += [unlock_command]
    if unlock.over_tor(target):
        return ["torsocks", *ssh]
    return ssh


def _refuse_unpinned(name: str, shown: str, advice: str) -> None:
    known_hosts = hostkeys.known_hosts_path(Path.home())
    if not hostkeys.is_pinned(known_hosts, hostkeys.host_key_alias(name)):
        raise LimError(
            f"No host key is pinned for {shown}, so lim cannot tell this device from another one. "
            f"{advice}"
        )


def _select_record(records: list[tuple[str, dict]]) -> tuple[str, dict] | None:
    ui.info("Saved devices:")
    for index, (name, record) in enumerate(records, 1):
        ui.info(f"  {index}) {name} -> {record['target']}")
    while True:
        answer = ui.ask("Pick a number, or Enter to type an address:")
        if not answer:
            return None
        if answer.isdecimal() and 1 <= int(answer) <= len(records):
            return records[int(answer) - 1]
        ui.ask_again(f"Type a number from 1 to {len(records)}, or only Enter.")


def _names_a_host(typed: str) -> bool:
    with contextlib.suppress(ValueError):
        return bool(ipaddress.ip_address(typed))
    return "." in typed and unlock.HOSTNAME.fullmatch(typed) is not None


def _saved_device(name: str, record: dict) -> _Device:
    _refuse_unpinned(name, name, TO_A_NEW_KEY)
    saved = record["target"]
    typed = unlock.without_end_dot(ui.ask(f"Address of the device (Enter for {saved}):"))
    if not (ui.at_a_terminal() or typed in ("", name) or _names_a_host(typed)):
        raise LimError(ui.NOT_FROM_A_PIPE)
    return _Device(name, typed or saved, record.get("key", ""), record.get("unlock_command", ""))


def _ask_key() -> str:
    while True:
        typed = ui.ask("Path to your SSH private key (Enter to let ssh choose):")
        if not typed:
            return ""
        path = system.user_path(typed)
        if problem := hostkeys.path_problem(path):
            ui.ask_again(problem)
            continue
        try:
            path.read_bytes()
        except OSError as exc:
            ui.ask_again(f"lim cannot read {path}: {exc.strerror}.")
        else:
            return str(path)


def _typed_device(advice: str) -> _Device:
    while not (address := ui.ask("Address of the device, an onion address, an IP or a name:")):
        ui.ask_again("lim needs the address.")
    address = unlock.without_end_dot(address)
    _refuse_unpinned(address, address if ui.at_a_terminal() else "the address", advice)
    key = _ask_key()
    debian = ui.confirm("Does the device run Raspberry Pi OS or another Debian?")
    return _Device(address, address, key, DEBIAN_COMMAND if debian else "")


def _opened_by_debian(code: int, output: str) -> bool:
    return code == 0 or (code == runner.SSH_FAILED and output.rstrip().endswith(DEBIAN_SUCCESS))


def _opened_by_arch(code: int, output: str) -> bool:
    questions = list(ARCH_PROMPT.finditer(output))
    answer = output[questions[-1].end() :].strip() if questions else output
    if ARCH_GOES_ON in answer:
        return True
    return bool(questions) and code in (0, ARCH_OPENED) and not answer


def _explain(device: _Device, code: int, output: str) -> LimError:
    if code == runner.SSH_FAILED and ANY_PROMPT.search(output):
        return LimError(
            f"The connection to {device.address} ended before {device.name} confirmed the "
            "passphrase. If the device starts now, it is unlocked all the same; otherwise start "
            "again."
        )
    if code == runner.SSH_FAILED:
        tor = " and that tor runs on this machine" if unlock.over_tor(device.address) else ""
        return LimError(
            f"The connection to {device.address} failed or broke off; ssh names the reason above. "
            f"Check that the device is on and waits for its passphrase{tor}, then start again."
        )
    return LimError(
        f"{device.name} did not confirm the passphrase. If its answer above says that no key fits "
        "or that the password is bad, check the keyboard layout and Caps Lock, then start again. "
        "If the device starts now, it is unlocked all the same."
    )


def remote_unlock() -> None:
    system.require_tools("ssh")
    records = unlock.load_records()
    picked = _select_record(records) if records else None
    if not records:
        ui.warning(NOTHING_SAVED)
    advice = TO_THE_LIST if records else TO_THE_OTHER_MACHINE
    device = _saved_device(*picked) if picked else _typed_device(advice)
    alias = hostkeys.host_key_alias(device.name)
    if unlock.over_tor(device.address):
        system.require_tools("torsocks")
        ui.info("The way leads through Tor; tor must run on this machine. This can take a minute.")
    argv = build_unlock_argv(device.address, device.key, device.unlock_command, alias)
    without_a_question = not device.unlock_command and not ui.at_a_terminal()
    if not without_a_question:
        ui.info("Type the passphrase of the disk as soon as the device asks for it.")
    with system.finish_first():
        code, output = runner.stream(argv, with_errors=without_a_question)
    opened = _opened_by_debian if device.unlock_command else _opened_by_arch
    if not opened(code, output):
        raise _explain(device, code, output)
    ui.success(f"{device.name} took the passphrase and goes on starting.")
