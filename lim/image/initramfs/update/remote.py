import io
import pwd
import re
import secrets
import shlex
import subprocess
import tarfile
from pathlib import Path

from lim import config
from lim.core import runner, system, ui
from lim.core.errors import LimError
from lim.core.runner import SSH_FAILED
from lim.image.initramfs.update import files, register, remote_target, run
from lim.image.initramfs.update.options import (
    CHECK_OUTDATED,
    BootUpdateMode,
    BootUpdateOptions,
    forward_flags,
)
from lim.image.initramfs.update.remote_target import Connection, ssh_argv

COMMAND_NOT_FOUND = 127
LOST_UPDATE = (
    "If the connection broke during the update, lim on that system restores its backup unless "
    f"the update was already complete. {register.RUN_AGAIN}"
)
TEMP_DIR = re.compile(r"/[A-Za-z0-9._/-]+")
MAIN_SCRIPT = config.REPOSITORY_PATH / "main.py"
PYTHON_CHECK = ["python3", "-I", "-c", "import yaml"]


def capture(argv: list[str], data: bytes) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(argv, input=data, capture_output=True, check=False)
    except FileNotFoundError:
        raise LimError(f"Command {argv[0]} is missing; please install it.") from None


def _ssh_failure(connection: Connection, detail: str) -> LimError:
    return LimError(
        f"SSH to {connection.user}@{connection.address} failed: the host is unreachable, its sshd "
        "gives this login no terminal (PermitTTY no), or the host key does not match "
        f"{connection.alias()}. {detail}".strip()
    )


def _require_python(connection: Connection) -> None:
    result = capture(ssh_argv(connection, PYTHON_CHECK, tty=True), b"")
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


def package_archive(keys: tuple[Path, ...], answer_key: str, request: str) -> bytes:
    buffer = io.BytesIO()
    texts = {f"keys/{index}.pub": files.public_key(key) for index, key in enumerate(keys)}
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        archive.add(MAIN_SCRIPT, arcname="main.py")
        archive.add(config.PACKAGE_ROOT, arcname="lim", filter=_skip_cache)
        secret = {register.KEY_FILE.name: answer_key, register.REQUEST_FILE.name: request}
        for name, text in {**secret, **texts}.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o600
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def _check_outcome(connection: Connection, code: int, answer: object) -> None:
    if code == SSH_FAILED:
        raise _ssh_failure(connection, "")
    if code not in (0, CHECK_OUTDATED):
        raise LimError(f"The boot file check on {connection.address} failed (exit {code}).")
    try:
        current = register.check_current_from(answer)
    except LimError as exc:
        raise LimError(
            f"The boot file check on {connection.address} failed (exit {code}): no completion "
            "result arrived that lim can trust. The command stopped there before it finished, or "
            f"foreign text got into its answer; run it again. {exc}"
        ) from exc
    if current != (code == 0):
        raise LimError(
            f"The boot file check on {connection.address} failed: exit {code} contradicts "
            f"its completion result {register.CHECK_STATES[current]!r}."
        )
    files.end_check(connection.name, current=current)


def _update_outcome(
    connection: Connection, record: dict, options: BootUpdateOptions, code: int, answer: object
) -> None:
    try:
        result = register.result_from(answer)
    except LimError as exc:
        if code == 0:
            raise LimError(
                f"The boot update on {connection.address} is complete, but no result arrived that "
                "lim can trust, so nothing is recorded or pinned here. "
                f"{exc} {register.RUN_AGAIN}"
            ) from exc
        if code == SSH_FAILED:
            raise _ssh_failure(connection, LOST_UPDATE) from None
        if code < 0:
            raise LimError(f"ssh was killed by signal {-code}. {LOST_UPDATE}") from None
        raise LimError(
            f"The boot update on {connection.address} failed (exit {code}). The messages above "
            "say why and, once the update had written, whether its backup is restored there. No "
            f"reboot is offered. After a Ctrl+C: {register.RUN_AGAIN}"
        ) from None
    register.register_or_fail(options, (connection.name, record), result, connection.pins)
    if code != 0:
        raise LimError(
            f"ssh ended with exit {code}, but the boot update on {connection.address} is "
            "complete, and its unlock address and keys are saved here. No reboot is offered."
        )


def _run_update(
    connection: Connection,
    record: dict,
    directory: str,
    options: BootUpdateOptions,
    answer_key: str,
) -> None:
    plain = [] if ui.at_a_terminal() else ["env", "NO_COLOR=1"]
    command = [
        *("sudo", *plain, "python3", "-I", "-B", f"{directory}/main.py"),
        *("--type", "boot-update", "--running-system", "--auto-confirm"),
        *forward_flags(options, directory),
    ]
    code, output = runner.stream(ssh_argv(connection, command, tty=True), with_errors=False)
    answer = register.answered(output, answer_key)
    if options.check:
        _check_outcome(connection, code, answer)
    else:
        _update_outcome(connection, record, options, code, answer)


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
    connection: Connection,
    record: dict,
    options: BootUpdateOptions,
    archive: bytes,
    answer_key: str,
) -> None:
    _require_python(connection)
    directory = _make_dir(connection)
    try:
        _remote(connection, ["tar", "-x", "-C", directory], archive)
        with system.finish_first():
            _run_update(connection, record, directory, options, answer_key)
    finally:
        _remove_dir(connection, directory)


def _wants_a_reboot(address: str) -> bool:
    try:
        return ui.confirm(f"Reboot {address} now?")
    except EOFError:
        return False


def offer_reboot(connection: Connection, record: dict) -> None:
    ui.info(
        f"Unlock the next boot with: lim --type remote-unlock (record {connection.name}, "
        f"{record.get('target')})"
    )
    if not _wants_a_reboot(connection.address):
        ui.info("Not rebooting; the new initramfs takes effect at the next boot.")
        return
    code, _ = runner.stream(ssh_argv(connection, ["sudo", "reboot"], tty=True), with_errors=False)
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
    answer_key = secrets.token_hex(32)
    with remote_target.only_run(connection.name, check=options.check):
        request = remote_target.request_token(connection.name, options)
        archive = package_archive(options.authorized_keys, answer_key, request)
        _session(connection, record, options, archive, answer_key)
    if not options.check:
        offer_reboot(connection, record)
