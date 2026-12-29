from pathlib import Path

from lim import packages
from lim.core import ui
from lim.image.initramfs import get_backend
from lim.image.initramfs.update import guard
from lim.image.plan import ImagePlan
from lim.image.security import package_hooks
from lim.image.security.boot_rights import FSTAB_PATH, restrict_boot_mount
from lim.image.security.tang import flow as tang_flow
from lim.image.security.tang.options import TangOptions
from lim.image.session import ImageSession
from lim.packages import install_packages


def configure_encryption(
    plan: ImagePlan, session: ImageSession, authorized_keys: Path, tang: TangOptions
) -> str | None:
    root = session.root_mount_path
    backend = get_backend(plan.distribution)
    ui.info("Setting up the encryption...")
    ui.info("Installing the packages it needs...")
    luks_packages = " ".join(packages.get_packages(backend.luks_package_collection()))
    with packages.deferred_initramfs_builds(root):
        install_packages(plan.distribution, root, luks_packages)

    backend.install_authorized_key(root, authorized_keys)

    onion_address = None
    if plan.tor_unlock:
        onion_address = backend.install_tor_unlock(plan.distribution, root)

    backend.register_encrypted_root(plan, session, root)
    restrict_boot_mount(root / FSTAB_PATH)
    backend.configure_initramfs(plan, root)
    if tang.binds():
        with packages.deferred_initramfs_builds(root):
            tang_flow.bind(backend, tang_flow.target(session), tang)
    backend.create_initramfs(root)
    boot = Path(session.boot_bind_target())
    guard.require_unlock_entries(backend, root, boot, tor=plan.tor_unlock, as_before=guard.ALL_NEW)
    backend.configure_bootloader(plan, session, root)
    if tang.binds():
        package_hooks.baseline(root, session.boot_mount_path)
    tang_flow.forget(tang)
    return onion_address
