from pathlib import Path

from lim import packages
from lim.core import fsutil, ui
from lim.image.initramfs import get_backend
from lim.image.initramfs.update import guard
from lim.image.plan import ImagePlan
from lim.image.security import package_hooks
from lim.image.security.tang import flow as tang_flow
from lim.image.security.tang.options import TangOptions
from lim.image.session import ImageSession
from lim.packages import install_packages

BOOT_MASK_OPTIONS = ("fmask=0177", "dmask=0077")
_MASK_OPTION_PREFIXES = ("umask=", "fmask=", "dmask=")
_OPTIONS_FIELD = 3


def restrict_boot_mount(fstab_path: Path) -> None:
    lines = fstab_path.read_text().splitlines()
    restricted = False
    for index, line in enumerate(lines):
        fields = line.split()
        if (
            line.lstrip().startswith("#")
            or len(fields) <= _OPTIONS_FIELD
            or not fsutil.is_vfat_boot_entry(fields)
        ):
            continue
        options = [
            option
            for option in fields[_OPTIONS_FIELD].split(",")
            if not option.startswith(_MASK_OPTION_PREFIXES)
        ]
        fields[_OPTIONS_FIELD] = ",".join([*options, *BOOT_MASK_OPTIONS])
        lines[index] = "  ".join(fields)
        restricted = True
    if not restricted:
        ui.warning(f"{fstab_path} mounts no vfat /boot partition; nothing to restrict.")
        return
    ui.info(f"Restricting the boot partition mount to root in {fstab_path}...")
    fstab_path.write_text("".join(f"{line}\n" for line in lines))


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
    restrict_boot_mount(root / "etc/fstab")
    backend.configure_initramfs(plan, root)
    if tang.binds():
        with packages.deferred_initramfs_builds(root):
            tang_flow.bind(backend, tang_flow.target(session), tang)
    backend.create_initramfs(root)
    guard.require_unlock_entries(
        backend, root, Path(session.boot_bind_target()), tor=plan.tor_unlock
    )
    backend.configure_bootloader(plan, session, root)
    if tang.binds():
        package_hooks.baseline(root, session.boot_mount_path)
    tang_flow.forget(tang)
    return onion_address
