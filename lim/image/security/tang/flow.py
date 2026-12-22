import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from lim import packages
from lim.core import fsutil, ui
from lim.core.errors import LimError
from lim.image.initramfs import transport
from lim.image.initramfs.base import InitramfsBackend
from lim.image.security import package_hooks
from lim.image.security.tang import binding, clevis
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
        backend.install_files(where.root, ((source, _target_path(where), "0644"),))


class Undoable(Protocol):
    def commit(self) -> None: ...

    def abort(self) -> None: ...


@dataclass(frozen=True)
class ParkedTarget:
    path: Path
    parked: Path

    def commit(self) -> None:
        self.parked.unlink(missing_ok=True)

    def abort(self) -> None:
        if self.parked.exists():
            self.parked.replace(self.path)


def stage(
    backend: InitramfsBackend, where: Target, tang: TangOptions, staged: list[Undoable]
) -> None:
    wanted = binding.request(tang)
    loaded = transport_config.load(tang.transport_config)
    names = package_names(backend, tang.transport)
    install_packages(backend.package_family(), where.root, " ".join(names))
    backend.install_tang_transport(where.root, loaded, tang.transport_config)
    package_hooks.install(backend, where.root)
    slot, pending = binding.add(where.root, where.device, wanted)
    staged.append(pending)
    _stage_unlock_target(backend, where, slot)


def written_paths(backend: InitramfsBackend, root: Path, tang: TangOptions) -> tuple[str, ...]:
    if not tang.binds():
        return ()
    return (*package_hooks.written_paths(backend), *backend.boot_config_paths(root))


def _commit(staged: list[Undoable]) -> None:
    for item in staged:
        item.commit()


def attempt(step: Callable[[], None]) -> LimError | OSError | None:
    try:
        step()
    except (LimError, OSError) as exc:
        return exc
    return None


def _failure(item: ParkedTarget | binding.Pending, exc: LimError | OSError, device: str) -> str:
    if isinstance(item, ParkedTarget):
        return f"deleting the parked unlock target {item.parked} failed ({exc}); delete it by hand."
    return (
        f"removing the old Clevis keyslot(s) {clevis.slot_names(item.stale)} of {device} "
        f"failed ({exc}); clevis luks list -d {device} shows which still unlock it; remove "
        f"each with clevis luks unbind -d {device} -s <slot>."
    )


def bind(backend: InitramfsBackend, where: Target, tang: TangOptions) -> None:
    staged: list[Undoable] = []
    stage(backend, where, tang, staged)
    _commit(staged)


def stage_removal(where: Target, staged: list[Undoable]) -> None:
    pending = binding.removal(where.root, where.device)
    staged.append(pending)
    path = _target_path(where)
    fsutil.refuse_symlinks(where.root, path)
    if path.exists():
        parked = path.with_name(f"{path.name}.removed")
        path.replace(parked)
        staged.append(ParkedTarget(path, parked))
    ui.info(
        f"Removing {len(pending.stale)} Clevis keyslot(s) after the rebuild; the dropbear "
        "unlock stays as it is."
    )


def preflight(device: str, tang: TangOptions) -> None:
    if tang.binds():
        binding.preflight(device, binding.request(tang))


@dataclass(frozen=True)
class Change:
    backend: InitramfsBackend
    where: Target
    tang: TangOptions
    staged: list[Undoable]

    def apply(self) -> None:
        if self.tang.binds():
            stage(self.backend, self.where, self.tang, self.staged)
        elif self.tang.remove:
            stage_removal(self.where, self.staged)
        else:
            binding.report_duplicates(self.where.device)

    def _abort(self, failure: BaseException) -> None:
        try:
            for item in self.staged:
                item.abort()
        except (LimError, OSError) as exc:
            raise LimError(
                f"{failure} Undoing the staged Tang change failed too ({exc}); the old keyslot "
                "stays, so the restored boot side still unlocks."
            ) from failure

    def guarded(self, step: Callable[[], str]) -> str:
        try:
            return step()
        except BaseException as exc:
            self._abort(exc)
            raise

    def _settle(self) -> None:
        failed = [(item, exc) for item in self.staged if (exc := attempt(item.commit)) is not None]
        if failed:
            notes = " Also, ".join(_failure(item, exc, self.where.device) for item, exc in failed)
            raise LimError(f"Boot side updated, but {notes}") from failed[0][1]

    def commit(self, finish: Callable[[], None]) -> None:
        failure = None
        try:
            self._settle()
        except LimError as exc:
            failure = exc
            raise
        finally:
            try:
                finish()
            except (LimError, OSError) as exc:
                if failure is None:
                    raise
                raise LimError(f"{failure} Finishing the run failed too ({exc}).") from failure


def forget(tang: TangOptions) -> None:
    if not tang.binds():
        return
    try:
        tang.transport_config.unlink()
    except OSError:
        ui.warning(f"Delete {tang.transport_config} by hand: lim could not remove it.")
        return
    ui.info(f"Deleted the transport config {tang.transport_config} after the bind.")
