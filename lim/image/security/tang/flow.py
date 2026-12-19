import tempfile
from dataclasses import dataclass
from pathlib import Path

from lim import packages
from lim.core import fsutil, ui
from lim.image.initramfs import transport
from lim.image.initramfs.base import InitramfsBackend
from lim.image.security import package_hooks
from lim.image.security.tang import binding
from lim.image.security.tang import config as transport_config
from lim.image.security.tang.options import TangOptions
from lim.image.session import ImageSession
from lim.packages import install_packages

WIREGUARD_COLLECTION = "server/wireguard"


@dataclass(frozen=True)
class Target:
    root: Path
    device: str
    luks_uuid: str
    mapper_name: str


def target(session: ImageSession) -> Target:
    return Target(
        session.root_mount_path,
        session.root_partition_path,
        session.root_partition_uuid,
        session.root_mapper_name,
    )


def package_names(backend: InitramfsBackend, transport_name: str) -> list[str]:
    collections = {
        "wireguard": WIREGUARD_COLLECTION,
        "tor": backend.tor_package_collection(),
    }
    return packages.get_packages(backend.tang_package_collection(), collections[transport_name])


def _target_path(where: Target) -> Path:
    return where.root / transport.STAGING_DIR / transport.UNLOCK_TARGET


def _stage_unlock_target(backend: InitramfsBackend, where: Target, slot: int) -> None:
    with tempfile.TemporaryDirectory() as scratch:
        source = Path(scratch) / transport.UNLOCK_TARGET
        source.write_text(f"{where.luks_uuid} {slot} {where.mapper_name}\n", encoding="utf-8")
        backend.install_files(((source, _target_path(where), "0644"),))


def bind(backend: InitramfsBackend, where: Target, tang: TangOptions) -> None:
    wanted = binding.request(tang)
    loaded = transport_config.load(tang.transport_config)
    names = package_names(backend, tang.transport)
    install_packages(backend.package_family(), where.root, " ".join(names))
    backend.install_tang_transport(where.root, loaded, tang.transport_config)
    package_hooks.install(backend, where.root)
    slot = binding.bind(where.root, where.device, wanted)
    _stage_unlock_target(backend, where, slot)


def remove(where: Target) -> None:
    removed = binding.remove(where.root, where.device)
    path = _target_path(where)
    fsutil.refuse_symlinks(where.root, path)
    path.unlink(missing_ok=True)
    ui.info(f"Removed {removed} Clevis keyslot(s); the dropbear unlock stays as it is.")


def preflight(device: str, tang: TangOptions) -> None:
    if tang.binds():
        binding.preflight(device, binding.request(tang))


def apply(backend: InitramfsBackend, where: Target, tang: TangOptions) -> None:
    if tang.binds():
        bind(backend, where, tang)
    elif tang.remove:
        remove(where)
    else:
        binding.report_duplicates(where.device)


def forget(tang: TangOptions) -> None:
    if not tang.binds():
        return
    try:
        tang.transport_config.unlink()
    except OSError:
        ui.warning(f"Delete {tang.transport_config} by hand: lim could not remove it.")
        return
    ui.info(f"Deleted the transport config {tang.transport_config} after the bind.")
