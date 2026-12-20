import io
import json
import pwd
import re
import shlex
import subprocess
import sys
import tarfile
from pathlib import Path

from lim import config
from lim.core import system, ui
from lim.core.errors import LimError
from lim.image.initramfs.update import files, register, remote_target, run
from lim.image.initramfs.update.options import (
    CHECK_OUTDATED,
    BootUpdateMode,
    BootUpdateOptions,
)
from lim.image.initramfs.update.remote_target import Connection, ssh_argv

SSH_FAILED = 255
COMMAND_NOT_FOUND = 127
CHUNK_SIZE = 4096
TEMP_DIR = re.compile(r"/[A-Za-z0-9._/-]+")
MAIN_SCRIPT = config.REPOSITORY_PATH / "main.py"
PYTHON_CHECK = ["python3", "-I", "-c", "import yaml"]
FORWARDED_FLAGS = (
    ("check", "--check"),
    ("add_tor_unlock", "--add-tor-unlock"),
    ("replace_authorized_keys", "--replace-authorized-keys"),
    ("rotate_onion", "--rotate-onion"),
    ("rotate_host_keys", "--rotate-host-keys"),
    ("rotate_system_host_keys", "--rotate-system-host-keys"),
)


def capture(argv: list[str], data: bytes) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(argv, input=data, capture_output=True, check=False)
    except FileNotFoundError:
        raise LimError(f"Command {argv[0]} is missing; please install it.") from None


def stream(argv: list[str]) -> tuple[int, str]:
    try:
        process = subprocess.Popen(argv, stdout=subprocess.PIPE)
    except FileNotFoundError:
        raise LimError(f"Command {argv[0]} is missing; please install it.") from None
    chunks = []
    for chunk in iter(lambda: process.stdout.read1(CHUNK_SIZE), b""):
        sys.stdout.buffer.write(chunk)
        sys.stdout.buffer.flush()
        chunks.append(chunk)
    return process.wait(), b"".join(chunks).decode(errors="replace")


def _ssh_failure(connection: Connection, detail: str) -> LimError:
    return LimError(
        f"SSH to {connection.user}@{connection.address} failed: the host key does not match "
        f"{connection.alias()} or the host is unreachable. {detail}".strip()
    )


def _require_python(connection: Connection) -> None:
    result = capture(ssh_argv(connection, PYTHON_CHECK, tty=False), b"")
    if result.returncode == SSH_FAILED:
        raise _ssh_failure(connection, result.stderr.decode(errors="replace").strip())
    if result.returncode == COMMAND_NOT_FOUND:
        raise LimError(
            f"python3 is missing on {connection.address}; install its python3 package there "
            "(python on Arch) and run again."
        )
    if result.returncode != 0:
        raise LimError(
            f"python3 on {connection.address} cannot import yaml; install python3-yaml "
            "(Debian, Raspberry Pi OS) or python-yaml (Arch) there and run again."
        )


def _remote(connection: Connection, command: list[str], data: bytes) -> str:
    result = capture(ssh_argv(connection, command, tty=False), data)
    detail = result.stderr.decode(errors="replace").strip()
    if result.returncode == SSH_FAILED:
        raise _ssh_failure(connection, detail)
    if result.returncode != 0:
        raise LimError(f"{shlex.join(command)} failed on {connection.address}: {detail}")
    return result.stdout.decode(errors="replace").strip()


def _skip_cache(info: tarfile.TarInfo) -> tarfile.TarInfo | None:
    return None if "__pycache__" in info.name.split("/") else info


def package_archive(keys: tuple[Path, ...]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        archive.add(MAIN_SCRIPT, arcname="main.py")
        archive.add(config.PACKAGE_ROOT, arcname="lim", filter=_skip_cache)
        for index, key in enumerate(keys):
            data = files.public_key(key).encode()
            info = tarfile.TarInfo(f"keys/{index}.pub")
            info.size = len(data)
            info.mode = 0o600
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def forward_flags(options: BootUpdateOptions, directory: str) -> list[str]:
    flags = [flag for field, flag in FORWARDED_FLAGS if getattr(options, field)]
    for index in range(len(options.authorized_keys)):
        flags += ["--authorized-key", f"{directory}/keys/{index}.pub"]
    return flags


def _last_json(output: str) -> object:
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if not lines:
        raise LimError("The boot update on the running system printed no result.")
    try:
        return json.loads(lines[-1])
    except ValueError as exc:
        raise LimError(f"The boot update's last line is no JSON result: {lines[-1]!r}.") from exc


def parse_result(output: str) -> register.BootResult:
    return register.result_from(_last_json(output))


def _check_outcome(connection: Connection, code: int, output: str) -> None:
    if code not in (0, CHECK_OUTDATED):
        raise LimError(f"The boot file check on {connection.address} failed (exit {code}).")
    try:
        current = register.check_current_from(_last_json(output))
    except LimError as exc:
        raise LimError(
            f"The boot file check on {connection.address} failed (exit {code}): no completion "
            f"result arrived, so the command stopped there before it finished. {exc}"
        ) from exc
    if current != (code == 0):
        raise LimError(
            f"The boot file check on {connection.address} failed: exit {code} contradicts "
            f"its completion result {register.CHECK_STATES[current]!r}."
        )
    if not current:
        raise SystemExit(CHECK_OUTDATED)


def _run_update(
    connection: Connection, directory: str, options: BootUpdateOptions
) -> register.BootResult | None:
    command = [
        *("sudo", "python3", "-I", "-B", f"{directory}/main.py"),
        *("--type", "boot-update", "--running-system", "--auto-confirm"),
        *forward_flags(options, directory),
    ]
    code, output = stream(ssh_argv(connection, command, tty=True))
    if code == SSH_FAILED:
        raise _ssh_failure(connection, "")
    if options.check:
        _check_outcome(connection, code, output)
        return None
    if code != 0:
        raise LimError(
            f"The boot update on {connection.address} failed (exit {code}); once it had "
            "written, it restored its backup there. No reboot is offered."
        )
    return parse_result(output)


def _make_dir(connection: Connection) -> str:
    directory = _remote(connection, ["mktemp", "-d"], b"")
    if not TEMP_DIR.fullmatch(directory):
        raise LimError(f"mktemp -d on {connection.address} returned no usable path: {directory!r}")
    return directory


def _remove_dir(connection: Connection, directory: str) -> None:
    try:
        _remote(connection, ["rm", "-rf", "--", directory], b"")
    except LimError as exc:
        ui.warning(f"Could not remove {directory} on {connection.address}: {exc}")


def _session(
    connection: Connection, options: BootUpdateOptions, archive: bytes
) -> tuple[register.BootResult | None, str]:
    _require_python(connection)
    directory = _make_dir(connection)
    result = None
    try:
        _remote(connection, ["tar", "-x", "-C", directory], archive)
        result = _run_update(connection, directory, options)
    finally:
        if result is None:
            _remove_dir(connection, directory)
    return result, directory


def offer_reboot(connection: Connection, record: dict) -> None:
    ui.info(
        f"Unlock the next boot with: lim --type remote-unlock (record {connection.name}, "
        f"{record.get('target')})"
    )
    if not ui.confirm(f"Reboot {connection.address} now? "):
        ui.info("Not rebooting; the new initramfs takes effect at the next boot.")
        return
    code, _ = stream(ssh_argv(connection, ["sudo", "reboot"], tty=True))
    if code == SSH_FAILED:
        ui.warning(
            f"SSH to {connection.address} ended with exit {SSH_FAILED}: the reboot closed the "
            "connection, or SSH failed before sudo reboot ran. The reboot is unconfirmed; "
            f"check that {connection.address} rebooted."
        )
    elif code != 0:
        raise LimError(f"sudo reboot failed on {connection.address} (exit {code}).")


def update_remote(options: BootUpdateOptions, mode: BootUpdateMode) -> None:
    if options.unlock_target is not None:
        raise LimError("--remote NAME already names the unlock record; remove --unlock-target.")
    run.validate(options)
    if not MAIN_SCRIPT.is_file():
        raise LimError(f"--remote ships {MAIN_SCRIPT}; run lim from its repository checkout.")
    home = Path(pwd.getpwnam(system.real_user()).pw_dir)
    connection, record = remote_target.connect(mode, home)
    result, directory = _session(connection, options, package_archive(options.authorized_keys))
    if result is None:
        ui.success(f"The boot side of {connection.name} is current.")
        return
    try:
        recorded = register.register(options, (connection.name, record), result)
    except (OSError, LimError) as exc:
        raise LimError(
            f"The boot side of {connection.name} is updated, but saving the unlock record or "
            f"host key pin failed ({exc})."
        ) from exc
    finally:
        _remove_dir(connection, directory)
    if not recorded:
        raise LimError(
            f"The boot side of {connection.name} is updated, but no unlock target is known, so "
            "nothing was recorded or pinned; not offering a reboot."
        )
    offer_reboot(connection, record)
