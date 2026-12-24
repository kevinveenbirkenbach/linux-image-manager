from pathlib import Path

from lim.core.errors import LimError
from lim.image.initramfs.base import InitramfsBackend
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.initramfs.mkinitcpio_hooks import MKINITCPIO_CONF_PATH
from lim.image.plan import ImagePlan

_BACKENDS: dict[str, type[InitramfsBackend]] = {
    "arch": MkinitcpioBackend,
    "manjaro": MkinitcpioBackend,
    "raspios": InitramfsToolsBackend,
    "moode": InitramfsToolsBackend,
    "retropie": InitramfsToolsBackend,
}


def get_backend(distribution: str | None) -> InitramfsBackend:
    if distribution not in _BACKENDS:
        raise LimError(f"No initramfs backend for distribution {distribution!r}.")
    return _BACKENDS[distribution]()


def can_encrypt(plan: ImagePlan) -> bool:
    return plan.distribution in _BACKENDS and get_backend(plan.distribution).configures_boot(plan)


def detect_backend(root: Path) -> InitramfsBackend:
    if (root / "etc/initramfs-tools").is_dir():
        return InitramfsToolsBackend()
    if (root / MKINITCPIO_CONF_PATH).is_file():
        return MkinitcpioBackend()
    raise LimError(
        f"Neither etc/initramfs-tools nor {MKINITCPIO_CONF_PATH} exists in {root}: "
        "no initramfs backend to update."
    )


__all__ = ["InitramfsBackend", "can_encrypt", "detect_backend", "get_backend"]
