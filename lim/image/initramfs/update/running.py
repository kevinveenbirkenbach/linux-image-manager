import json
from dataclasses import asdict, dataclass
from pathlib import Path

from lim.core.errors import LimError
from lim.image.initramfs import InitramfsBackend, detect_backend
from lim.image.initramfs.update import files, guard, register, run
from lim.image.initramfs.update.options import (
    CHECK_OUTDATED,
    BootUpdateMode,
    BootUpdateOptions,
)

ROOT = Path("/")
BACKUP_PARENT = Path("/var/backups/lim/boot")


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


def _apply_and_guard(
    options: BootUpdateOptions,
    target: RunningSystem,
    backend: InitramfsBackend,
    prepared: run.Prepared,
) -> str:
    root, boot = target.root_mount_path, target.boot_mount_path
    before = guard.stamps(backend.initramfs_images(root, boot))
    onion = run.apply_steps(options, target, backend, prepared.tor_packages)
    guard.require_rewritten(backend.initramfs_images(root, boot), before)
    tor = run.refreshes_tor(options, backend, root)
    guard.require_unlock_entries(backend, root, boot, tor=tor)
    return onion


def update_running_system(
    options: BootUpdateOptions, root: Path, backup_parent: Path
) -> register.BootResult | None:
    target = RunningSystem(root, boot_dir(root))
    backend = detect_backend(root)
    current = files.report(backend, root, options)
    if options.check:
        if not current:
            raise SystemExit(CHECK_OUTDATED)
        return None
    run.refuse_unsafe(options, backend, root)
    prepared = run.prepare(options, target, backend, backup_parent)
    onion = run.with_rollback(
        prepared, target, lambda: _apply_and_guard(options, target, backend, prepared)
    )
    return register.result_of(backend, root, onion)


def run_running_system(options: BootUpdateOptions, mode: BootUpdateMode) -> None:
    _refuse_flags(options, mode)
    run.validate(options)
    result = update_running_system(options, ROOT, BACKUP_PARENT)
    if result is not None:
        print(json.dumps(asdict(result)), flush=True)
