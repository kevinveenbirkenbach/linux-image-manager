import os
import shlex

from lim.core import runner, system, ui
from lim.core.errors import LimError

LOGICAL_VOLUME = "lvm"


def _stays_open(mapper_path: str, reason: str) -> LimError:
    return LimError(f'{mapper_path} stays open, because {reason}, then run "lim --type umount".')


def _report(mapper_path: str, tool: str, columns: str, *which: str) -> list[list[str]]:
    try:
        report = runner.output([tool, "--noheadings", "--options", columns, *which], sudo=True)
    except LimError as exc:
        reason = "LVM does not say what is on it: close its volume group first"
        raise LimError(f"{exc}\n{_stays_open(mapper_path, reason)}") from exc
    return [line.split() for line in report.splitlines()]


def _refuse_other_layers(mapper_path: str, above: list[list[str]]) -> None:
    for name, kind in above:
        if kind != LOGICAL_VOLUME:
            raise _stays_open(mapper_path, f"{name} ({kind}) on it is open too: close that first")


def _deactivate(members: str) -> list[str]:
    return ["vgchange", "--activate", "n", "--select", members]


def _refuse_other_disks(mapper_path: str, group: str, members: str) -> None:
    columns = "pv_name,pv_pe_alloc_count"
    for path, used in _report(mapper_path, "pvs", columns, "--select", members):
        if int(used) and os.path.realpath(path) != os.path.realpath(mapper_path):
            raise _stays_open(
                mapper_path,
                f"the volume group {group} on it lies on another disk too: close the group first, "
                f'with "{shlex.join(_deactivate(members))}"',
            )


def _refuse_volumes_in_use(mapper_path: str, members: str) -> None:
    columns = "lv_dm_path,lv_layout,lv_device_open"
    for path, layout, *state in _report(mapper_path, "lvs", columns, "--select", members):
        held_by_its_own_volumes = "pool" in layout.split(",")
        if state == ["open"] and not held_by_its_own_volumes:
            name = path if path.isprintable() else ascii(path)
            raise _stays_open(
                mapper_path,
                f"the logical volume {name} on it is in use: unmount it or end what uses it first",
            )


def layers_above(mapper_path: str) -> list[list[str]]:
    tree = runner.output(["lsblk", "-nrpo", "NAME,TYPE", mapper_path])
    return [line.split() for line in tree.splitlines()][1:]


def close(mapper_path: str) -> None:
    above = layers_above(mapper_path)
    if not above:
        return
    _refuse_other_layers(mapper_path, above)
    system.require_tools("lvs", "pvs", "vgchange")
    runner.wait_for_partitions()
    try:
        ((uuid, group),) = _report(mapper_path, "pvs", "vg_uuid,vg_name", mapper_path)
        members = f"vg_uuid={uuid}"
        _refuse_other_disks(mapper_path, group, members)
        _refuse_volumes_in_use(mapper_path, members)
    except ValueError as exc:
        reason = "lim cannot read what LVM says about it: close its volume group first"
        raise _stays_open(mapper_path, reason) from exc
    ui.info(f"Closing the volume group {group}, which was started on {mapper_path}...")
    if runner.run(_deactivate(members), sudo=True, check=False).returncode:
        reason = f"the volume group {group} on it cannot be closed: end what uses it first"
        raise _stays_open(mapper_path, reason)
