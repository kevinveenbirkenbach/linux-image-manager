from dataclasses import dataclass
from pathlib import Path

from lim.core import runner, system, ui
from lim.core.errors import LimError
from lim.image import session as image_session
from lim.image.security.tang import clevis
from lim.image.security.tang.options import TangOptions


@dataclass(frozen=True)
class BindRequest:
    adv: dict
    relay_url: str
    direct_url: str

    def urls(self) -> frozenset[str]:
        return frozenset({self.relay_url, self.direct_url})

    def adv_keys(self) -> str:
        return clevis.canonical_keys(self.adv)

    def config(self) -> str:
        return clevis.pin_config(self.adv, self.relay_url, self.direct_url)


def request(tang: TangOptions) -> BindRequest:
    return BindRequest(clevis.read_adv(tang.adv), tang.relay_url, tang.url)


def read_bindings(device: str) -> list[clevis.Binding]:
    return clevis.bindings(runner.output(clevis.metadata_argv(device), sudo=True))


def to_tang(device: str) -> list[clevis.Binding]:
    return [binding for binding in read_bindings(device) if binding.urls]


def unbind(root: Path, device: str, found: list[clevis.Binding]) -> None:
    for binding in found:
        ui.info(f"Removing Clevis keyslot {binding.slot} of {device}...")
        image_session.chroot_run(root, clevis.unbind_argv(device, binding.slot))


def _new(device: str, before: list[clevis.Binding]) -> list[clevis.Binding]:
    known = {binding.slot for binding in before}
    return [binding for binding in read_bindings(device) if binding.slot not in known]


@dataclass(frozen=True)
class Pending:
    root: Path
    device: str
    before: list[clevis.Binding]
    stale: list[clevis.Binding]

    def commit(self) -> None:
        unbind(self.root, self.device, self.stale)

    def abort(self) -> None:
        unbind(self.root, self.device, _new(self.device, self.before))


def _added(device: str, before: list[clevis.Binding]) -> list[clevis.Binding]:
    try:
        return _new(device, before)
    except LimError as exc:
        raise LimError(
            f"{exc} clevis luks bind had already added a keyslot on {device}, unchecked; if "
            f"clevis luks list -d {device} still shows it, remove it with "
            f"clevis luks unbind -d {device} -s <slot>."
        ) from exc


def _verify(
    root: Path, device: str, new: list[clevis.Binding], wanted: BindRequest
) -> clevis.Binding:
    listed = clevis.parse_list(image_session.chroot_output(root, clevis.list_argv(device)))
    if (
        len(new) != 1
        or not clevis.listed_matches(listed, new[0].slot, wanted.urls())
        or not clevis.carries(new[0], wanted.adv_keys(), wanted.urls())
    ):
        raise LimError(
            f"clevis luks list shows no single new keyslot with this Tang binding on {device}; "
            "the old binding stays in place."
        )
    return new[0]


@system.unstoppable()
def _remove_unchecked(
    root: Path, device: str, new: list[clevis.Binding], failure: LimError
) -> None:
    try:
        unbind(root, device, new)
    except LimError as exc:
        raise LimError(
            f"{failure} Removing the unchecked new keyslot(s) {clevis.slot_names(new)} failed "
            f"too ({exc}); remove each with clevis luks unbind -d {device} -s <slot>."
        ) from failure


def preflight(device: str, wanted: BindRequest) -> None:
    found = clevis.server_bindings(read_bindings(device), wanted.urls())
    if len(found) > 1:
        clevis.resolve_duplicates(found, wanted.adv_keys(), wanted.urls())


def _name_others(device: str, others: list[clevis.Binding]) -> None:
    if others:
        ui.warning(
            f"Clevis keyslot(s) {clevis.slot_names(others)} of {device} belong to a Tang server "
            "with other addresses, and it can still open this disk. If you replaced that server, "
            "wait until the new one has unlocked the disk, then run on that system for each slot: "
            "clevis luks unbind -d <its LUKS partition> -s <slot>."
        )


def add(root: Path, device: str, wanted: BindRequest, staged: list[Pending]) -> int:
    before = read_bindings(device)
    found = clevis.server_bindings(before, wanted.urls())
    _name_others(device, [other for other in before if other.urls and other not in found])
    if len(found) > 1:
        keep, extra = clevis.resolve_duplicates(found, wanted.adv_keys(), wanted.urls())
        ui.warning(
            f"Keeping Clevis keyslot {keep.slot}; removing duplicate(s) {clevis.slot_names(extra)}."
        )
        staged.append(Pending(root, device, before, extra))
        return keep.slot
    if found and clevis.carries(found[0], wanted.adv_keys(), wanted.urls()):
        ui.info(f"Clevis keyslot {found[0].slot} already carries this Tang binding.")
        return found[0].slot
    staged.append(Pending(root, device, before, found))
    runner.run(
        image_session.in_chroot(root, clevis.bind_argv(device, wanted.config())),
        sudo=True,
        error_msg=f"clevis luks bind failed on {device}; the old binding stays in place.",
    )
    new = _added(device, before)
    try:
        checked = _verify(root, device, new, wanted)
    except LimError as exc:
        _remove_unchecked(root, device, new, exc)
        raise
    return checked.slot


def removal(root: Path, device: str) -> Pending:
    before = read_bindings(device)
    found = [binding for binding in before if binding.urls]
    if not found:
        ui.info(f"{device} has no Clevis keyslot bound to a Tang server.")
    return Pending(root, device, before, found)


def report_duplicates(device: str) -> bool:
    groups = clevis.duplicate_groups(read_bindings(device))
    for group in groups:
        ui.warning(
            f"Clevis keyslots {clevis.slot_names(group)} of {device} are bound to the same Tang "
            "server; run boot-update with --tang-adv and --tang-transport-config to keep one."
        )
    return bool(groups)
