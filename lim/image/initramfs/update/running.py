from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from itertools import pairwise
from pathlib import Path

from lim.core import fsutil, runner, system, ui
from lim.core.errors import LimError
from lim.image.initramfs import InitramfsBackend, detect_backend, keygen
from lim.image.initramfs.update import (
    backup,
    files,
    guard,
    register,
    remote_target,
    run,
)
from lim.image.initramfs.update.options import (
    CHECK_OUTDATED,
    BootUpdateMode,
    BootUpdateOptions,
)
from lim.image.security import package_hooks
from lim.image.security.tamper import transaction
from lim.image.security.tang import binding, boot_files

ROOT = Path("/")
BACKUP_PARENT = Path("/var/backups/lim/boot")
SSHD_UNITS = ("ssh.service", "sshd.service")
BOOT_MOUNT_POINTS = ("/boot", "/boot/firmware")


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


def _require_mounted_boot(root: Path) -> None:
    named = {fields[1].rstrip("/") for fields in fsutil.mount_entries(root / "etc/fstab")}
    for point in sorted(named.intersection(BOOT_MOUNT_POINTS)):
        if not (root / point.lstrip("/")).is_mount():
            raise LimError(
                f"/etc/fstab names a boot partition at {point}, but nothing is mounted there, so "
                "an update would not reach what this system boots. Mount it and run again; "
                "nothing was changed."
            )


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
    onion = run.apply_steps(
        options,
        target,
        backend,
        prepared.tor_packages,
        lambda: guard.rebuild(backend, root, boot, refresh, changes_unlock=True),
    )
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
    if not runner.succeeds(["systemctl", "restart", sshd]):
        state = f"{sshd} failed to start after that too; start it on the console"
    elif isinstance(failure, backup.RestoreError):
        state = f"{sshd} serves the host keys that are on the disk now"
    else:
        state = f"{sshd} serves the restored host keys again"
    raise LimError(f"{failure} {state}.") from failure


def _checked(target: RunningSystem) -> boot_files.Refresh:
    root = target.root_mount_path
    try:
        return boot_files.check(root, target.boot_mount_path, ())
    except boot_files.TamperedBootError as exc:
        payload = {"source": "boot-update", "paths": exc.paths}
        transaction.deliver(root, "tamper", payload, ("tamper",))
        raise


@contextmanager
def _package_lock(backend: InitramfsBackend, root: Path) -> Iterator[None]:
    adapter = transaction.ADAPTERS[package_hooks.package_manager(backend)]
    with system.finish_first() as stops, adapter.exclusive(root), system.on_stop(system.interrupt):
        if stops:
            raise KeyboardInterrupt(stops[0])
        yield


def _install_packages(
    options: BootUpdateOptions, target: RunningSystem, backend: InitramfsBackend
) -> None:
    root = target.root_mount_path
    missing = run.tor_missing(options, backend, root)
    if not missing:
        return
    with _package_lock(backend, root):
        _checked(target)
    ui.warning(f"{' '.join(missing)} is installed before the backup and stays after a rollback.")
    backend.install_tor_packages(backend.package_family(), root, missing)


def _update(
    options: BootUpdateOptions,
    target: RunningSystem,
    backend: InitramfsBackend,
    backup_parent: Path,
    sshd: str | None,
) -> register.BootResult:
    refresh = _checked(target)
    prepared = run.prepare(options, target, backend, backup_parent, ())

    def steps() -> register.BootResult:
        onion = _apply_and_guard(options, target, backend, prepared, refresh)
        result = register.result_of(backend, target.root_mount_path, onion)
        system.ignore_stops()
        if sshd is not None:
            _serve_rotated_keys(sshd)
        return result

    try:
        return backup.with_rollback(prepared, target, steps)
    except LimError as exc:
        if sshd is not None and isinstance(exc.__cause__, SshdRestartError):
            _restart_restored(sshd, exc)
        raise


def _encrypted_root(root: Path) -> str | None:
    source = runner.output(["findmnt", "-nvo", "SOURCE", str(root)], check=False)
    tree = runner.output(["lsblk", "-nrpso", "NAME,TYPE", source], check=False) if source else ""
    layers = [line.split() for line in tree.splitlines()]
    below = [device for (_, kind), (device, _) in pairwise(layers) if kind == "crypt"]
    return below[0] if below else None


def check_running_system(options: BootUpdateOptions, root: Path) -> bool:
    _require_mounted_boot(root)
    current = files.report(detect_backend(root), root, boot_dir(root), options)
    device = _encrypted_root(root)
    return not (device and binding.report_duplicates(device)) and current


def update_running_system(
    options: BootUpdateOptions, root: Path, backup_parent: Path
) -> register.BootResult:
    _require_mounted_boot(root)
    target = RunningSystem(root, boot_dir(root))
    backend = detect_backend(root)
    files.report(backend, root, target.boot_mount_path, options)
    run.refuse_unsafe(options, backend, root)
    sshd = sshd_unit() if options.rotate_system_host_keys else None
    _install_packages(options, target, backend)
    with _package_lock(backend, root):
        return _update(options, target, backend, backup_parent, sshd)


def _still_to_do(options: BootUpdateOptions, root: Path, token: str) -> BootUpdateOptions:
    kept = remote_target.kept_result(root, token) if options.rotates() else None
    if kept is None:
        return options
    hostname = root / keygen.ONION_STAGING_DIR / "hostname"
    onion = hostname.read_text().strip() if kept.get("onion") and hostname.is_file() else ""
    if asdict(register.result_of(detect_backend(root), root, onion)) != kept:
        ui.warning("The keys changed since the run whose result got lost, so new ones are made.")
        return options
    ui.warning(
        "An earlier run of this command made its new keys already, but its result did not arrive, "
        "so this run keeps those keys. Run the command once more if you want new ones."
    )
    return options.without_rotations()


def _update_once(
    options: BootUpdateOptions, root: Path, backup_parent: Path, token: str
) -> register.BootResult:
    result = update_running_system(_still_to_do(options, root, token), root, backup_parent)
    if options.rotates():
        remote_target.keep_result(root, token, asdict(result))
    return result


def run_running_system(options: BootUpdateOptions, mode: BootUpdateMode) -> None:
    _refuse_flags(options, mode)
    run.validate(options)
    key = register.received_key()
    if not options.check:
        token = register.received_request()
        register.answer(key, asdict(_update_once(options, ROOT, BACKUP_PARENT, token)))
        return
    current = check_running_system(options, ROOT)
    register.answer(key, register.check_state(current=current))
    if not current:
        raise SystemExit(CHECK_OUTDATED)
