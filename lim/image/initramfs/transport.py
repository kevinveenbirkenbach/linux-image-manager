import os
import re
from pathlib import Path

from lim import config
from lim.core.errors import LimError
from lim.image.security.tang.config import TransportConfig

STAGING_DIR = "etc/lim/tang"
TANG_SOURCE_DIR = config.CONFIGURATION_PATH / "tang"
TRANSPORT_HOOK = "lim-tang-transport"
UNLOCK_HOOK = "lim-tang-unlock"
UNLOCK_TARGET = "unlock-target"
ONION_LABEL = re.compile(r"[a-z2-7]+")

Placement = tuple[Path, Path, str]


def _private_file(scratch: Path, name: str, text: str) -> Path:
    path = scratch / name
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def _wireguard_placements(
    root: Path, transport: TransportConfig, scratch: Path
) -> tuple[Placement, ...]:
    interface = _private_file(scratch, "wg0.conf", transport.section["config"])
    return ((interface, root / STAGING_DIR / "wg0.conf", "0600"),)


def _tor_placements(root: Path, transport: TransportConfig, scratch: Path) -> tuple[Placement, ...]:
    label = transport.section["onion"].lower().removesuffix(".onion")
    if not ONION_LABEL.fullmatch(label):
        raise LimError("The onion address of the transport config is not a valid .onion name.")
    staging = root / STAGING_DIR
    authorization = _private_file(
        scratch, "auth_private", f"{label}:{transport.section['client_auth_key']}\n"
    )
    return (
        (TANG_SOURCE_DIR / "torrc-client", staging / "tor-client-torrc", "0644"),
        (TANG_SOURCE_DIR / "proxy.env", staging / "proxy.env", "0644"),
        (authorization, staging / "tor-auth" / f"{label}.auth_private", "0600"),
    )


def data_placements(
    root: Path, transport: TransportConfig, config_path: Path, scratch: Path
) -> tuple[Placement, ...]:
    staging = root / STAGING_DIR
    common = (
        (config_path, staging / "transport-config", "0600"),
        (TANG_SOURCE_DIR / "transport.sh", staging / "transport.sh", "0644"),
        (TANG_SOURCE_DIR / "unlock.sh", staging / "unlock.sh", "0644"),
    )
    by_transport = {"wireguard": _wireguard_placements, "tor": _tor_placements}
    return (*common, *by_transport[transport.transport](root, transport, scratch))
