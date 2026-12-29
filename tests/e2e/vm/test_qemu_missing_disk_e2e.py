import shutil
from dataclasses import dataclass
from pathlib import Path

import pytest

from lim.core.device import Device
from tests.e2e._dialog import Step
from tests.e2e.qemu import _data_disks, _harness
from tests.e2e.qemu._config import QemuSpec
from tests.e2e.qemu._data_disks import Guest
from tests.e2e.qemu._harness import HarnessConfig
from tests.e2e.storage import _blockdev
from tests.e2e.storage._blockdev import (
    ADD_KEY,
    Drive,
    confirm,
    new_passphrase,
    passphrase_after,
    select,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
DISK_MIB = 1200
STARTED = {"running", "degraded"}
SINGLE, FIRST, SECOND = (Drive(Device(name)) for name in ("vdb", "vdc", "vdd"))
_MISSING = [tool for tool in _data_disks.REQUIRED_TOOLS if shutil.which(tool) is None]

pytestmark = [
    pytest.mark.e2e_vm,
    pytest.mark.e2e_net,
    pytest.mark.skipif(bool(_MISSING), reason=f"QEMU needs: {', '.join(_MISSING)}"),
]


@dataclass(frozen=True)
class Machine:
    spec: QemuSpec
    disks: dict[str, Path]
    folders: dict[str, str]

    def without(self, *missing: str) -> list[Path]:
        return [disk for name, disk in self.disks.items() if name not in missing]


def _registered_folder(guest: Guest, known: list[str]) -> str:
    lines = [line.split() for line in guest.tell("cat", "/etc/fstab").splitlines()]
    (folder,) = {line[1] for line in lines if line[2] == "btrfs"} - {*known}
    return folder


def _set_up(guest: Guest) -> dict[str, str]:
    guest.lim(
        "single",
        [select(SINGLE), confirm(SINGLE), Step("overwritten with zeros", ""), *new_passphrase()],
    )
    guest.lim("single-boot", [select(SINGLE), passphrase_after(ADD_KEY)])
    single = _registered_folder(guest, [])
    pair = [select(FIRST), select(SECOND)]
    guest.lim("raid1", [*pair, confirm(FIRST), confirm(SECOND), *new_passphrase()])
    guest.lim("raid1-boot", [*pair, passphrase_after(ADD_KEY), passphrase_after(ADD_KEY)])
    return {"single": single, "raid1": _registered_folder(guest, [single])}


@pytest.fixture(scope="module")
def machine(tmp_path_factory):
    work_dir = tmp_path_factory.mktemp("missing-disk")
    cfg = HarnessConfig(repo_root=REPO_ROOT, work_dir=work_dir, os_family="plain")
    names = ("single", "first", "second")
    disks = {name: _blockdev.sparse(work_dir / f"{name}.img", DISK_MIB) for name in names}
    with _harness.prepared(cfg) as (ssh_key, net):
        spec = _harness.build(cfg, ssh_key, net)
        with _data_disks.started(spec, [*disks.values()]) as guest:
            folders = _set_up(guest)
        yield Machine(spec, disks, folders)


def _active_since(guest: Guest, unit: str) -> int:
    shown = ("--value", "--property=ActiveEnterTimestampMonotonic")
    return int(guest.tell("systemctl", "show", *shown, unit))


def _mounted(guest: Guest) -> set[str]:
    return set(guest.tell("findmnt", "-rno", "TARGET").splitlines())


def test_every_disk_is_mounted_before_the_local_file_systems_are_reached(machine):
    with _data_disks.started(machine.spec, machine.without()) as guest:
        assert guest.state() in STARTED
        reached = _active_since(guest, "local-fs.target")
        for folder in machine.folders.values():
            unit = guest.tell("systemd-escape", "--path", "--suffix=mount", folder)
            assert 0 < _active_since(guest, unit) <= reached, folder


@pytest.mark.parametrize(
    ("missing", "left"), [("single", "raid1"), ("first", "single"), ("second", "single")]
)
def test_the_machine_starts_without_a_registered_disk(machine, missing, left):
    with _data_disks.started(machine.spec, machine.without(missing)) as guest:
        assert guest.state() in STARTED
        guest.tell("systemctl", "is-active", "multi-user.target")
        assert _mounted(guest) & {*machine.folders.values()} == {machine.folders[left]}
