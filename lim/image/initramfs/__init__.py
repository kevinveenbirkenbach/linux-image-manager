from pathlib import Path

from lim.core.errors import LimError
from lim.image.initramfs.base import InitramfsBackend
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.mkinitcpio import MKINITCPIO_CONF_PATH, MkinitcpioBackend

_MKINITCPIO = frozenset({"arch", "manjaro"})
_INITRAMFS_TOOLS = frozenset({"raspios", "moode", "retropie"})


def get_backend(distribution: str | None) -> InitramfsBackend:
    if distribution in _MKINITCPIO:
        return MkinitcpioBackend()
    if distribution in _INITRAMFS_TOOLS:
        return InitramfsToolsBackend()
    raise LimError(f"No initramfs backend for distribution {distribution!r}.")


def detect_backend(root: Path) -> InitramfsBackend:
    if (root / "etc/initramfs-tools").is_dir():
        return InitramfsToolsBackend()
    if (root / MKINITCPIO_CONF_PATH).is_file():
        return MkinitcpioBackend()
    raise LimError(
        f"Neither etc/initramfs-tools nor {MKINITCPIO_CONF_PATH} exists in {root}: "
        "no initramfs backend to update."
    )


__all__ = ["InitramfsBackend", "detect_backend", "get_backend"]
