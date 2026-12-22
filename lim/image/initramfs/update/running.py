import json
from dataclasses import asdict, dataclass
from pathlib import Path

from lim.core import runner, ui
from lim.core.errors import LimError
from lim.image.initramfs import InitramfsBackend, detect_backend
from lim.image.initramfs.update import backup, files, guard, register, run
from lim.image.initramfs.update.options import (
    CHECK_OUTDATED,
    BootUpdateMode,
    BootUpdateOptions,
)
from lim.image.security.tang import boot_files

ROOT = Path("/")
BACKUP_PARENT = Path("/var/backups/lim/boot")
SSHD_UNITS = ("ssh.service", "sshd.service")


class SshdRestartError(LimError):
    pass


@dataclass(frozen=True)
class RunningSystem:
    root_mount_path: Path
    boot_mount_path: Path

    def boot_bind_target(self) -> str:
        return str(self.boot_mount_path)


def boot_dir(root: Path) -> Path:
    firmware = root / "boot/firmware"
    return firmware if (firmware / "config.txt").is_file() else root / "boot"


def _refuse_flags(options: BootUpdateOptions, mode: BootUpdateMode) -> None:
    if mode.remote_requested():
        raise LimError("--running-system takes no --remote, --address or --remote-user.")
    if options.unlock_target is not None:
        raise LimError("--running-system takes no --unlock-target; the host records the result.")


def sshd_unit() -> str:
    for unit in SSHD_UNITS:
        if runner.succeeds(["systemctl", "cat", "--", unit]):
            return unit
    raise LimError(
        f"Neither {' nor '.join(SSHD_UNITS)} exists here, so sshd cannot be restarted to serve "
        "the rotated host keys; nothing was changed."
    )


def _apply_and_guard(
    options: BootUpdateOptions,
    target: RunningSystem,
    backend: InitramfsBackend,
    prepared: backup.Prepared,
    refresh: boot_files.Refresh,
) -> str:
    root, boot = target.root_mount_path, target.boot_mount_path
    before = guard.stamps(backend.initramfs_images(root, boot))
    onion = run.apply_steps(
        options, target, backend, prepared.tor_packages, lambda: backend.rebuild_initramfs(root)
    )
    guard.require_rewritten(backend.initramfs_images(root, boot), before)
    boot_files.refuse_stale(root, boot, refresh)
    tor = run.refreshes_tor(options, backend, root)
    guard.require_unlock_entries(backend, root, boot, tor=tor)
    boot_files.take_over(root, boot, refresh)
    return onion


def _serve_rotated_keys(sshd: str) -> None:
    runner.run(
        ["sshd", "-t"],
        error_msg=(
            "sshd -t rejects the sshd configuration with the rotated host keys, so "
            f"{sshd} was not restarted and keeps serving the old keys."
        ),
    )
    try:
        runner.run(
            ["systemctl", "restart", sshd],
            error_msg=f"Restarting {sshd} to serve the rotated host keys failed.",
        )
    except LimError as exc:
        raise SshdRestartError(str(exc)) from exc


def _restart_restored(sshd: str, failure: LimError) -> None:
    if runner.succeeds(["systemctl", "restart", sshd]):
        state = f"{sshd} serves the restored host keys again"
    else:
        state = f"{sshd} failed to start with the restored host keys too; start it on the console"
    raise LimError(f"{failure} {state}.") from failure


def _check(options: BootUpdateOptions, backend: InitramfsBackend, root: Path) -> None:
    current = files.report(backend, root, options)
    print(register.check_marker(current=current), flush=True)
    if not current:
        raise SystemExit(CHECK_OUTDATED)


def _install_packages(
    options: BootUpdateOptions, target: RunningSystem, backend: InitramfsBackend
) -> None:
    root = target.root_mount_path
    missing = run.tor_missing(options, backend, root)
    if not missing:
        return
    with boot_files.package_lock(root):
        boot_files.check(root, target.boot_mount_path, ())
    ui.warning(f"{' '.join(missing)} is installed before the backup and stays after a rollback.")
    backend.install_tor_packages(backend.package_family(), root, missing)


def _update(
    options: BootUpdateOptions,
    target: RunningSystem,
    backend: InitramfsBackend,
    backup_parent: Path,
    sshd: str | None,
) -> str:
    refresh = boot_files.check(target.root_mount_path, target.boot_mount_path, ())
    prepared = run.prepare(options, target, backend, backup_parent, ())

    def steps() -> str:
        onion = _apply_and_guard(options, target, backend, prepared, refresh)
        if sshd is not None:
            _serve_rotated_keys(sshd)
        return onion

    try:
        return backup.with_rollback(prepared, target, steps)
    except LimError as exc:
        if sshd is not None and isinstance(exc.__cause__, SshdRestartError):
            _restart_restored(sshd, exc)
        raise


def update_running_system(
    options: BootUpdateOptions, root: Path, backup_parent: Path
) -> register.BootResult | None:
    target = RunningSystem(root, boot_dir(root))
    backend = detect_backend(root)
    if options.check:
        _check(options, backend, root)
        return None
    files.report(backend, root, options)
    run.refuse_unsafe(options, backend, root)
    sshd = sshd_unit() if options.rotate_system_host_keys else None
    _install_packages(options, target, backend)
    with boot_files.package_lock(root):
        onion = _update(options, target, backend, backup_parent, sshd)
    return register.result_of(backend, root, onion)


def run_running_system(options: BootUpdateOptions, mode: BootUpdateMode) -> None:
    _refuse_flags(options, mode)
    run.validate(options)
    result = update_running_system(options, ROOT, BACKUP_PARENT)
    if result is not None:
        print(json.dumps(asdict(result)), flush=True)
