from pathlib import Path

from lim.core import ui
from lim.core.errors import LimError
from lim.image.session import chroot_script

ONION_STAGING_DIR = "etc/tor/initramfs-onion"
TORRC_STAGING_PATH = "etc/tor/initramfs-torrc"


def generate_onion_keys(root: Path) -> str:
    hostname_path = root / ONION_STAGING_DIR / "hostname"
    if hostname_path.is_file():
        ui.info("Onion keys already exist, keeping the existing address.")
    else:
        ui.info("Generating onion service keys (offline, inside the chroot)...")
        chroot_script(
            root,
            "onion-keygen.sh",
            f"/{ONION_STAGING_DIR}",
            error_msg="Onion key generation failed.",
        )
        if not hostname_path.is_file():
            raise LimError(f"Onion key generation produced no {hostname_path}.")
    return hostname_path.read_text().strip()
