from pathlib import Path

from lim import packages
from lim.core import ui
from lim.image.initramfs import get_backend
from lim.image.plan import ImagePlan
from lim.image.session import ImageSession, install_packages


def configure_encryption(
    plan: ImagePlan, session: ImageSession, authorized_keys: Path
) -> str | None:
    root = session.root_mount_path
    backend = get_backend(plan.distribution)
    ui.info("Setup encryption...")
    ui.info("Installing neccessary software...")
    install_packages(
        plan.distribution,
        root,
        " ".join(packages.get_packages(backend.luks_package_collection())),
    )

    backend.install_authorized_key(root, authorized_keys)

    onion_address = None
    if plan.tor_unlock:
        onion_address = backend.install_tor_unlock(plan, root)

    backend.register_encrypted_root(plan, session, root)
    backend.configure_initramfs(plan, root)
    backend.configure_bootloader(plan, session, root)
    return onion_address
