import json
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path

from tests.e2e._dialog import Step
from tests.e2e.fixtures import account
from tests.e2e.qemu import _timing
from tests.e2e.qemu._config import QemuSpec
from tests.e2e.qemu.boot import _delivery
from tests.e2e.qemu.boot import _unlock as boot_unlock
from tests.e2e.qemu.boot import _update as boot_update

QEMU_DIR = Path(__file__).resolve().parents[1]
IMAGE_SCRIPT = QEMU_DIR / "scripts" / "tang" / "image.sh"
WATCHER_SEND = QEMU_DIR / "tang" / "watcher-send.sh"
WATCHER_MARKER = "LIM_E2E_WATCHER"
BIND_PROMPT_MARKER = "boot file hash hooks"


@dataclass(frozen=True)
class Binding:
    url: str
    transport: str
    config: Path
    adv: Path
    relay_url: str

    def flags(self) -> list[str]:
        return [
            "--tang-url",
            self.url,
            "--tang-transport",
            self.transport,
            "--tang-transport-config",
            str(self.config),
            "--tang-adv",
            str(self.adv),
            "--tang-relay-url",
            self.relay_url,
        ]


@dataclass(frozen=True)
class Report:
    kind: str
    payload: dict


def prepare(spec: QemuSpec) -> None:
    account.sudo(
        ["bash", str(IMAGE_SCRIPT), "prepare", str(spec.image_path), str(WATCHER_SEND)],
        spec.passphrase.encode(),
    )


def tamper(spec: QemuSpec, boot_file: str) -> str:
    account.sudo(["bash", str(IMAGE_SCRIPT), "tamper", str(spec.image_path), boot_file], None)
    return boot_file


def bind(spec: QemuSpec, binding: Binding) -> QemuSpec:
    existing_key = Step(BIND_PROMPT_MARKER, spec.passphrase)
    return boot_update.update(spec, binding.flags(), [existing_key])


def unbind(spec: QemuSpec) -> QemuSpec:
    return boot_update.update(spec, ["--remove-tang-unlock"], [])


def keyslots(spec: QemuSpec) -> dict[str, dict]:
    with boot_update.attached(spec.image_path) as loop:
        dump = ["cryptsetup", "luksDump", "--dump-json-metadata", f"{loop}p2"]
        return json.loads(account.sudo(dump, None))["keyslots"]


def initramfs_files(spec: QemuSpec) -> set[str]:
    listing = subprocess.run(
        ["lsinitramfs", str(spec.initramfs_path)], capture_output=True, text=True, check=True
    )
    return {Path(line).name for line in listing.stdout.splitlines()}


def start_order(spec: QemuSpec, folder: Path) -> list[str]:
    subprocess.run(["unmkinitramfs", str(spec.initramfs_path), str(folder)], check=True)
    (scripts,) = [path.parent for path in folder.rglob("scripts/functions")]
    orders = [(scripts / stage / "ORDER").read_text() for stage in ("init-premount", "local-top")]
    lines = [line for order in orders for line in order.splitlines()]
    return [Path(line.split()[0]).name for line in lines if line.startswith("/scripts/")]


def _fresh_boot(spec: QemuSpec) -> None:
    _delivery.ssh_log_path(spec).unlink(missing_ok=True)


def delivered(spec: QemuSpec) -> bool:
    return _delivery.ssh_log_path(spec).is_file()


def boot_by_tang(spec: QemuSpec, transport: str) -> None:
    _fresh_boot(spec)
    budget = _timing.boot_budget(spec.accel, transport)
    boot_unlock.boot_and_unlock(
        spec,
        replace(budget, initial_delivery_delay=budget.unlock_timeout, probe_interval=None),
    )


def boot_by_passphrase_after(spec: QemuSpec, hold: int) -> None:
    _fresh_boot(spec)
    budget = _timing.boot_budget(spec.accel, "direct")
    boot_unlock.boot_and_unlock(
        spec,
        replace(
            budget,
            initial_delivery_delay=hold,
            unlock_timeout=budget.unlock_timeout + hold,
            probe_interval=None,
        ),
    )


def watcher_reports(spec: QemuSpec) -> list[Report]:
    reports = []
    for line in spec.serial_log.read_text(errors="replace").splitlines():
        start = line.find(WATCHER_MARKER + " ")
        if start < 0:
            continue
        kind, _, payload = line[start + len(WATCHER_MARKER) + 1 :].strip().partition(" ")
        reports.append(Report(kind, json.loads(payload)))
    return reports
