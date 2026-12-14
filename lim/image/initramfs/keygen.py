import re
from pathlib import Path

from lim.core import ui
from lim.core.errors import LimError
from lim.image.session import chroot_script

ONION_STAGING_DIR = "etc/tor/initramfs-onion"
TORRC_STAGING_PATH = "etc/tor/initramfs-torrc"
ONION_ADDRESS = re.compile(r"[a-z2-7]{56}\.onion")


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
    address = hostname_path.read_text().strip()
    if not ONION_ADDRESS.fullmatch(address):
        raise LimError(
            f"{hostname_path} holds no v3 onion address; refusing to write it into the "
            "unlock record and the SSH config."
        )
    return address
