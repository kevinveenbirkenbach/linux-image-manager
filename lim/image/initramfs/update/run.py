import shutil
from collections.abc import Callable
from pathlib import Path

from lim.core import device as device_module
from lim.core import fsutil, system, ui, write_plan
from lim.core.errors import LimError
from lim.image import crossarch
from lim.image.initramfs import detect_backend, keygen, old_keys
from lim.image.initramfs.base import InitramfsBackend
from lim.image.initramfs.update import backup, files, guard, records, register
from lim.image.initramfs.update.options import BootUpdateOptions
from lim.image.security import boot_rights, unlock
from lim.image.security.tang import binding, boot_files
from lim.image.security.tang import flow as tang_flow
from lim.image.security.tang.options import TangOptions
from lim.image.session import ImageSession


def validate(options: BootUpdateOptions) -> None:
    if options.replace_authorized_keys and not options.authorized_keys:
        raise LimError("--replace-authorized-keys needs at least one --authorized-key.")
    files.refuse_unusable_keys(options.authorized_keys)
    if options.rotate_system_host_keys and not options.rotate_host_keys:
        raise LimError("--rotate-system-host-keys needs --rotate-host-keys.")
    if options.pins_only() and options.authorized_keys:
        raise LimError(
            "--unlock-target alone only pins the system host keys; with --authorized-key it "
            "needs --replace-authorized-keys or another recording flag (--add-tor-unlock, "
            "--rotate-onion, --rotate-host-keys or --accept-boot-file)."
        )


def refreshes_tor(options: BootUpdateOptions, backend: InitramfsBackend, root: Path) -> bool:
    return options.add_tor_unlock or files.tor_enabled(backend, root)


def tor_missing(options: BootUpdateOptions, backend: InitramfsBackend, root: Path) -> list[str]:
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
        "system, and each SSH client that knows the old key would see a host key mismatch. Add "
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
    rebuild: Callable[[], None],
) -> str:
    root = session.root_mount_path
    onion = ""
    boot_rights.close(backend, root, Path(session.boot_bind_target()))
    if options.rotates():
        old_keys.replacement_starts(backend, root)
    if options.authorized_keys:
        files.write_authorized_keys(backend, root, options)
    if refreshes_tor(options, backend, root):
        onion = _refresh_tor(options, backend, root, tor_packages)
        boot = session.boot_mount_path
        boot_files.own_edit(root, boot, lambda: backend.enable_tor_boot(root, boot))
    if options.rotate_host_keys:
        backend.rotate_host_keys(root)
    rebuild()
    return onion


def prepare(
    options: BootUpdateOptions,
    session: ImageSession,
    backend: InitramfsBackend,
    parent: Path,
    staged: tuple[str, ...],
) -> backup.Prepared:
    root = session.root_mount_path
    tor_packages = tor_missing(options, backend, root)
    host_keys = backend.shared_host_key_paths() if options.rotate_host_keys else ()
    tor = backend.boot_config_paths(root) if refreshes_tor(options, backend, root) else ()
    extra = tuple(dict.fromkeys((*host_keys, *tor, *staged)))
    return backup.Prepared(backup.create(parent, session, extra), extra, tor_packages)


def _finish(
    prepared: backup.Prepared, session: ImageSession, tang: TangOptions, record: Callable[[], None]
) -> None:
    tang_flow.forget(tang)
    steps = (lambda: backup.restore_resolver(prepared.backup_dir, session), record)
    failed = [exc for step in steps if (exc := tang_flow.attempt(step)) is not None]
    if failed:
        raise LimError(
            f"Boot side updated, but saving the boot file hashes, the unlock record or "
            f"host key pin failed, or restoring resolv.conf failed "
            f"({'; '.join(map(str, failed))}); the previous state is kept in "
            f"{prepared.backup_dir}."
        ) from failed[0]


def update_image(
    options: BootUpdateOptions, session: ImageSession, backend: InitramfsBackend, tang: TangOptions
) -> None:
    root, boot = session.root_mount_path, Path(session.boot_bind_target())
    refuse_unsafe(options, backend, root)
    hostname = register.hostname_of(root)
    selected = None
    if options.registers():
        name, record = records.select(options.unlock_target, session.root_partition_uuid, hostname)
        selected = (name, {**record, "hostname": hostname})
    tor = refreshes_tor(options, backend, root)
    boot_files.refuse_unrecorded(options.accept_boot_files, selected, tor=tor)
    tang_flow.preflight(session.root_partition_path, tang)
    session.mount_chroot_binds()
    refresh = boot_files.check(root, session.boot_mount_path, options.accept_boot_files)
    absent = guard.before_removal(options, session, backend, tang)
    parent = backup.offline_parent(system.real_home(), unlock.record_name(hostname))
    staged = tang_flow.written_paths(backend, root, tang)
    prepared = prepare(options, session, backend, parent, staged)
    change = tang_flow.Change(backend, tang_flow.target(session), tang, [])
    alters = options.changes_unlock() or tang.binds()

    def rebuild() -> None:
        change.apply()
        kept = guard.rebuild(backend, root, session.boot_mount_path, refresh, changes_unlock=alters)
        as_before = guard.AsBefore(kept, absent)
        guard.require_unlock_entries(backend, root, boot, tor=tor, as_before=as_before)

    def steps() -> str:
        session.copy_resolv_conf()
        boot_files.accept(root, refresh)
        onion = apply_steps(options, session, backend, prepared.tor_packages, rebuild)
        system.ignore_stops()
        return onion

    onion = change.guarded(lambda: backup.with_rollback(prepared, session, steps))

    def record() -> None:
        boot_files.take_over(root, session.boot_mount_path, refresh)
        register.record_result(options, session, backend, onion, boot_files.note(selected, refresh))

    change.commit(lambda: _finish(prepared, session, tang, record))
    ui.success(f"Boot side updated; the previous state is kept in {prepared.backup_dir}.")
    old_keys.advise(backend, root)


def _check(options: BootUpdateOptions, session: ImageSession, tang: TangOptions) -> None:
    session.decrypt_root_read_only()
    session.mount_partitions_read_only()
    root = session.root_mount_path
    backend = detect_backend(root)
    current = files.report(backend, root, Path(session.boot_bind_target()), options)
    old_keys.advise(backend, root)
    guard.check_removal(options, session, backend, tang)
    duplicates = binding.report_duplicates(session.root_partition_path)
    if current and duplicates:
        ui.info("The boot files are current; the doubled Clevis keyslots above are what is left.")
        raise SystemExit(files.CHECK_OUTDATED)
    files.end_check(session.device.path, current=current)


def _run_on(session: ImageSession, options: BootUpdateOptions, tang: TangOptions) -> None:
    session.make_working_folder()
    session.make_mount_folders()
    if not session.root_is_luks():
        raise LimError(f"{session.device.path} is not a lim-encrypted image: its root is no LUKS.")
    if options.check:
        _check(options, session, tang)
        return
    if options.pins_only():
        session.decrypt_root_read_only()
        session.mount_partitions_read_only()
        register.pin_only(options.unlock_target, session)
        return
    write_plan.confirm_plan(session.device, write_plan.REWRITES_BOOT)
    session.decrypt_root()
    session.mount_partitions()
    root = session.root_mount_path
    backend = detect_backend(root)
    crossarch.ensure_ready(crossarch.image_architecture(root))
    files.report(backend, root, Path(session.boot_bind_target()), options)
    update_image(options, session, backend, tang)


@system.on_stop(system.interrupt)
def run_boot_update(options: BootUpdateOptions, tang: TangOptions) -> None:
    validate(options)
    if options.pins_only() and (tang.binds() or tang.remove):
        raise LimError(
            "--unlock-target alone only pins the system host keys and changes no boot file; "
            "the Tang options need a recording flag or a run without --unlock-target."
        )
    if not system.is_root():
        raise LimError("This script must be executed as root!")
    session = ImageSession(device_module.select_unmounted_device())
    try:
        _run_on(session, options, tang)
        system.ignore_stops()
    finally:
        session.destructor()
