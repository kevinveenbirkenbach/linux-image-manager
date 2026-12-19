import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from lim.core import device as device_module
from lim.core import fsutil, system, ui
from lim.core.errors import LimError
from lim.image import crossarch
from lim.image.initramfs import InitramfsBackend, detect_backend, keygen
from lim.image.initramfs.update import backup, files, records, register
from lim.image.initramfs.update.options import CHECK_OUTDATED, BootUpdateOptions
from lim.image.security import unlock
from lim.image.session import ImageSession


@dataclass(frozen=True)
class Prepared:
    backup_dir: Path
    extra: tuple[str, ...]
    tor_packages: list[str]


def validate(options: BootUpdateOptions) -> None:
    if options.replace_authorized_keys and not options.authorized_keys:
        raise LimError("--replace-authorized-keys needs at least one --authorized-key.")
    for path in options.authorized_keys:
        if not path.is_file():
            raise LimError(f"Authorized key {path} does not exist.")
    if options.rotate_system_host_keys and not options.rotate_host_keys:
        raise LimError("--rotate-system-host-keys needs --rotate-host-keys.")
    if _pins_only(options) and options.authorized_keys:
        raise LimError(
            "--unlock-target alone only pins the system host keys; with --authorized-key it "
            "needs --replace-authorized-keys or another recording flag."
        )


def refreshes_tor(options: BootUpdateOptions, backend: InitramfsBackend, root: Path) -> bool:
    return options.add_tor_unlock or files.tor_enabled(backend, root)


def _tor_packages(options: BootUpdateOptions, backend: InitramfsBackend, root: Path) -> list[str]:
    if not refreshes_tor(options, backend, root) or backend.tor_files_installed(root):
        return []
    return backend.missing_tor_packages(backend.package_family(), root)


def _refresh_tor(
    options: BootUpdateOptions, backend: InitramfsBackend, root: Path, tor_packages: list[str]
) -> str:
    onion_dir = root / keygen.ONION_STAGING_DIR
    hostname = onion_dir / "hostname"
    old = hostname.read_text().strip() if hostname.is_file() else None
    if options.rotate_onion and onion_dir.exists():
        fsutil.refuse_symlinks(root, onion_dir)
        shutil.rmtree(onion_dir)
    backend.install_tor_packages(backend.package_family(), root, tor_packages)
    onion = backend.install_tor_files(root, backend.tor_files(root))
    if options.rotate_onion:
        ui.warning(f"Onion address rotated: {old} -> {onion}")
    return onion


def _refuse_lost_onion(options: BootUpdateOptions, backend: InitramfsBackend, root: Path) -> None:
    if (
        options.rotate_onion
        or not refreshes_tor(options, backend, root)
        or (options.add_tor_unlock and not backend.tor_files_installed(root))
    ):
        return
    hostname = root / keygen.ONION_STAGING_DIR / "hostname"
    if hostname.is_file():
        return
    raise LimError(
        f"Tor unlock is installed, but its onion key copy {hostname} is missing; a refresh "
        "would create a new onion address. Pass --rotate-onion to move to a new address on "
        "purpose."
    )


def _refuse_shared_host_keys(options: BootUpdateOptions, backend: InitramfsBackend) -> None:
    if not options.rotate_host_keys or options.rotate_system_host_keys:
        return
    if not backend.shared_host_key_paths():
        return
    raise LimError(
        "This image's initramfs dropbear uses the system's OpenSSH host keys, so "
        "--rotate-host-keys would also replace the host keys sshd presents on the running "
        "system and every SSH client of it would see a host key mismatch. Add "
        "--rotate-system-host-keys to rotate both on purpose."
    )


def refuse_unsafe(options: BootUpdateOptions, backend: InitramfsBackend, root: Path) -> None:
    if options.rotate_onion and not refreshes_tor(options, backend, root):
        raise LimError("--rotate-onion needs Tor unlock; add it with --add-tor-unlock.")
    _refuse_lost_onion(options, backend, root)
    _refuse_shared_host_keys(options, backend)


def apply_steps(
    options: BootUpdateOptions,
    session: ImageSession,
    backend: InitramfsBackend,
    tor_packages: list[str],
) -> str:
    root = session.root_mount_path
    onion = ""
    if options.authorized_keys:
        files.write_authorized_keys(backend, root, options)
    if refreshes_tor(options, backend, root):
        onion = _refresh_tor(options, backend, root, tor_packages)
        backend.enable_tor_boot(root, session.boot_mount_path)
    if options.rotate_host_keys:
        backend.rotate_host_keys(root)
    backend.rebuild_initramfs(root)
    return onion


def _registers(options: BootUpdateOptions) -> bool:
    return (
        options.add_tor_unlock
        or options.rotate_onion
        or options.rotate_host_keys
        or options.replace_authorized_keys
    )


def _restore(prepared: Prepared, session: ImageSession, failure: BaseException) -> None:
    try:
        backup.restore(prepared.backup_dir, session, prepared.extra)
    except (OSError, LimError) as exc:
        raise LimError(
            f"Boot update failed ({failure!r}) and restoring the backup failed too ({exc}); "
            f"restore {prepared.backup_dir} by hand."
        ) from failure


def _backup_extra(
    options: BootUpdateOptions, backend: InitramfsBackend, root: Path
) -> tuple[str, ...]:
    host_keys = backend.shared_host_key_paths() if options.rotate_host_keys else ()
    tor = backend.tor_boot_config_paths(root) if refreshes_tor(options, backend, root) else ()
    return (*host_keys, *tor)


def prepare(
    options: BootUpdateOptions, session: ImageSession, backend: InitramfsBackend, parent: Path
) -> Prepared:
    root = session.root_mount_path
    tor_packages = _tor_packages(options, backend, root)
    extra = _backup_extra(options, backend, root)
    return Prepared(backup.create(parent, session, extra), extra, tor_packages)


def with_rollback(prepared: Prepared, session: ImageSession, step: Callable[[], str]) -> str:
    try:
        return step()
    except BaseException as exc:
        if prepared.tor_packages:
            ui.warning(
                f"The rollback removes no packages: {' '.join(prepared.tor_packages)} may stay "
                "installed in the image."
            )
        _restore(prepared, session, exc)
        if not isinstance(exc, Exception):
            raise
        raise LimError(
            f"Boot update failed ({exc}); restored the backup {prepared.backup_dir}."
        ) from exc


def _pins_only(options: BootUpdateOptions) -> bool:
    return options.unlock_target is not None and not _registers(options)


def update_image(
    options: BootUpdateOptions, session: ImageSession, backend: InitramfsBackend
) -> None:
    root = session.root_mount_path
    refuse_unsafe(options, backend, root)
    hostname = register.hostname_of(root)
    selected = None
    if _registers(options):
        name, record = records.select(options.unlock_target, session.root_partition_uuid, hostname)
        selected = (name, {**record, "hostname": hostname})
    parent = backup.offline_parent(system.real_home(), unlock.record_name(hostname))
    prepared = prepare(options, session, backend, parent)
    session.mount_chroot_binds()
    session.copy_resolv_conf()
    onion = with_rollback(
        prepared, session, lambda: apply_steps(options, session, backend, prepared.tor_packages)
    )
    backup.restore_resolver(prepared.backup_dir, session)
    try:
        if selected is not None:
            register.register(options, selected, register.result_of(backend, root, onion))
        else:
            register.pin_bound_system(session.root_partition_uuid, root)
    except (OSError, LimError) as exc:
        raise LimError(
            f"Boot side updated, but saving the unlock record or host key pin failed ({exc}); "
            f"the previous state is kept in {prepared.backup_dir}."
        ) from exc
    ui.success(f"Boot side updated; the previous state is kept in {prepared.backup_dir}.")


def _check(options: BootUpdateOptions, session: ImageSession) -> None:
    session.decrypt_root_read_only()
    session.mount_partitions_read_only()
    root = session.root_mount_path
    if not files.report(detect_backend(root), root, options):
        raise SystemExit(CHECK_OUTDATED)


def run_boot_update(options: BootUpdateOptions) -> None:
    validate(options)
    if not system.is_root():
        raise LimError("This script must be executed as root!")
    device = device_module.select_unmounted_device()
    session = ImageSession(device)
    try:
        session.make_working_folder()
        session.make_mount_folders()
        if not session.root_is_luks():
            raise LimError(f"{device.path} is not a lim-encrypted image: its root is no LUKS.")
        if options.check:
            _check(options, session)
            return
        if _pins_only(options):
            session.decrypt_root_read_only()
            session.mount_partitions_read_only()
            register.pin_only(options.unlock_target, session)
            return
        session.decrypt_root()
        session.mount_partitions()
        root = session.root_mount_path
        backend = detect_backend(root)
        crossarch.ensure_ready(crossarch.image_architecture(root))
        files.report(backend, root, options)
        update_image(options, session, backend)
    finally:
        session.destructor()
