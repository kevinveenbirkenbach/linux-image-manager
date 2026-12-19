import pwd
import shutil
from pathlib import Path

from lim.core import device as device_module
from lim.core import fsutil, system, ui
from lim.core.errors import LimError
from lim.image import crossarch
from lim.image.initramfs import InitramfsBackend, detect_backend, keygen
from lim.image.initramfs.update import backup, boot_files, files, records
from lim.image.initramfs.update.options import BootUpdateOptions
from lim.image.security import unlock
from lim.image.security.tang import binding
from lim.image.security.tang import flow as tang_flow
from lim.image.security.tang.options import TangOptions
from lim.image.session import ImageSession


def _validate(options: BootUpdateOptions) -> None:
    if options.replace_authorized_keys and not options.authorized_keys:
        raise LimError("--replace-authorized-keys needs at least one --authorized-key.")
    for path in options.authorized_keys:
        if not path.is_file():
            raise LimError(f"Authorized key {path} does not exist.")
    if options.rotate_system_host_keys and not options.rotate_host_keys:
        raise LimError("--rotate-system-host-keys needs --rotate-host-keys.")
    if options.unlock_target is not None and not _registers(options):
        raise LimError(
            "--unlock-target needs a run that records the unlock target: --add-tor-unlock, "
            "--rotate-onion, --rotate-host-keys, --replace-authorized-keys or --accept-boot-file."
        )


def _refreshes_tor(options: BootUpdateOptions, backend: InitramfsBackend, root: Path) -> bool:
    return options.add_tor_unlock or files.tor_enabled(backend, root)


def _tor_packages(options: BootUpdateOptions, backend: InitramfsBackend, root: Path) -> list[str]:
    if not _refreshes_tor(options, backend, root) or backend.tor_files_installed(root):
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
        or not _refreshes_tor(options, backend, root)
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


def _apply(
    options: BootUpdateOptions,
    session: ImageSession,
    backend: InitramfsBackend,
    tor_packages: list[str],
    tang: TangOptions,
) -> str:
    root = session.root_mount_path
    onion = ""
    if options.authorized_keys:
        files.write_authorized_keys(backend, root, options)
    if _refreshes_tor(options, backend, root):
        onion = _refresh_tor(options, backend, root, tor_packages)
        backend.enable_tor_boot(root, session.boot_mount_path)
    if options.rotate_host_keys:
        backend.rotate_host_keys(root)
    tang_flow.apply(backend, tang_flow.target(session), tang)
    backend.rebuild_initramfs(root)
    return onion


def _identity(options: BootUpdateOptions, record: dict) -> str:
    if options.authorized_keys and (options.replace_authorized_keys or not record.get("key")):
        return str(options.authorized_keys[0]).removesuffix(".pub")
    return record.get("key", "")


def _registers(options: BootUpdateOptions) -> bool:
    return (
        options.add_tor_unlock
        or options.rotate_onion
        or options.rotate_host_keys
        or options.replace_authorized_keys
        or bool(options.accept_boot_files)
    )


def _register(
    options: BootUpdateOptions,
    backend: InitramfsBackend,
    session: ImageSession,
    onion: str,
    selected: tuple[str, dict] | None,
) -> None:
    if selected is None:
        return
    entry = pwd.getpwnam(system.real_user())
    name, record = selected
    target = onion or record.get("target", "")
    if not target:
        ui.warning(f"No unlock target is known for {name}; nothing to record or pin.")
        return
    record.update(
        target=target,
        key=_identity(options, record),
        unlock_command=backend.unlock_command(),
    )
    unlock.store_and_pin(entry, name, record, backend.host_public_keys(session.root_mount_path))


def _restore(
    backup_dir: Path, session: ImageSession, extra: tuple[str, ...], failure: BaseException
) -> None:
    try:
        backup.restore(backup_dir, session, extra)
    except (OSError, LimError) as exc:
        raise LimError(
            f"Boot update failed ({failure!r}) and restoring the backup failed too ({exc}); "
            f"restore {backup_dir} by hand."
        ) from failure


def _backup_extra(
    options: BootUpdateOptions, backend: InitramfsBackend, root: Path
) -> tuple[str, ...]:
    host_keys = backend.shared_host_key_paths() if options.rotate_host_keys else ()
    tor = backend.tor_boot_config_paths(root) if _refreshes_tor(options, backend, root) else ()
    return (*host_keys, *tor)


def update_image(
    options: BootUpdateOptions, session: ImageSession, backend: InitramfsBackend, tang: TangOptions
) -> None:
    root = session.root_mount_path
    if options.rotate_onion and not _refreshes_tor(options, backend, root):
        raise LimError("--rotate-onion needs Tor unlock; add it with --add-tor-unlock.")
    _refuse_lost_onion(options, backend, root)
    _refuse_shared_host_keys(options, backend)
    hostname_path = root / "etc/hostname"
    hostname = hostname_path.read_text().strip() if hostname_path.is_file() else ""
    selected = None
    if _registers(options):
        name, record = records.select(options.unlock_target, session.root_partition_uuid, hostname)
        selected = (name, {**record, "hostname": hostname})
    tor = _refreshes_tor(options, backend, root)
    boot_files.refuse_unrecorded(options.accept_boot_files, selected, tor=tor)
    tang_flow.preflight(session.root_partition_path, tang)
    refresh = boot_files.check(root, session.boot_mount_path, options.accept_boot_files)
    tor_packages = _tor_packages(options, backend, root)
    extra = _backup_extra(options, backend, root)
    backup_dir = backup.create(system.real_home(), unlock.record_name(hostname), session, extra)
    session.mount_chroot_binds()
    session.copy_resolv_conf()
    try:
        onion = _apply(options, session, backend, tor_packages, tang)
    except BaseException as exc:
        if tor_packages:
            ui.warning(
                f"The rollback removes no packages: {' '.join(tor_packages)} may stay "
                "installed in the image."
            )
        _restore(backup_dir, session, extra, exc)
        if not isinstance(exc, Exception):
            raise
        raise LimError(f"Boot update failed ({exc}); restored the backup {backup_dir}.") from exc
    backup.restore_resolver(backup_dir, session)
    tang_flow.forget(tang)
    try:
        boot_files.take_over(root, session.boot_mount_path, refresh)
        _register(options, backend, session, onion, boot_files.note(selected, refresh))
    except (OSError, LimError) as exc:
        raise LimError(
            f"Boot side updated, but saving the boot file hashes, the unlock record or host key "
            f"pin failed ({exc}); "
            f"the previous state is kept in {backup_dir}."
        ) from exc
    ui.success(f"Boot side updated; the previous state is kept in {backup_dir}.")


def _check(options: BootUpdateOptions, session: ImageSession) -> None:
    session.decrypt_root_read_only()
    session.mount_partitions_read_only()
    root = session.root_mount_path
    current = files.report(detect_backend(root), root, options)
    if binding.report_duplicates(session.root_partition_path) or not current:
        raise SystemExit(1)


def run_boot_update(options: BootUpdateOptions, tang: TangOptions) -> None:
    _validate(options)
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
        session.decrypt_root()
        session.mount_partitions()
        root = session.root_mount_path
        backend = detect_backend(root)
        crossarch.ensure_ready(crossarch.image_architecture(root))
        files.report(backend, root, options)
        update_image(options, session, backend, tang)
    finally:
        session.destructor()
