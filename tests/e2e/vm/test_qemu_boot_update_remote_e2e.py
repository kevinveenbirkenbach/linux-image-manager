import dataclasses
import shutil
from pathlib import Path

import pytest

from tests.e2e import ssh_harness
from tests.e2e.fixtures import remote_operator
from tests.e2e.qemu import config as qemu_config
from tests.e2e.qemu import harness
from tests.e2e.qemu.boot import remote as boot_remote
from tests.e2e.qemu.boot import update as boot_update
from tests.e2e.qemu.harness import HarnessConfig

REPO_ROOT = Path(__file__).resolve().parents[3]
LOGIN = "lim-op"
_REQUIRED = [
    qemu_config.qemu_binary("x86_64"),
    "debootstrap",
    "cryptsetup",
    "tor",
    "torsocks",
    "ncat",
    "sfdisk",
    "mkfs.vfat",
    "losetup",
    "ssh",
    "ssh-keygen",
]
_MISSING = [tool for tool in _REQUIRED if shutil.which(tool) is None]

pytestmark = [
    pytest.mark.e2e_vm,
    pytest.mark.e2e_net,
    pytest.mark.skipif(
        bool(_MISSING), reason=f"QEMU remote boot-update needs: {', '.join(_MISSING)}"
    ),
]


def test_remote_boot_update_over_tor_then_unlock_after_reboot(tmp_path, monkeypatch):
    cfg = HarnessConfig(
        repo_root=REPO_ROOT,
        work_dir=tmp_path / "qemu-boot-update-remote",
        os_family="debian",
        unlock_transport="tor",
        partitioned=True,
        system_ssh_user=LOGIN,
    )
    new_key = tmp_path / "new_unlock_key"
    ssh_harness.keygen(new_key, "ed25519")
    flags = ["--authorized-key", f"{new_key}.pub", "--replace-authorized-keys"]
    with harness.prepared(cfg) as (ssh_key, net):
        built = harness.build(cfg, ssh_key, net)
        operator = remote_operator.operator(tmp_path / "home", monkeypatch)
        target = boot_remote.operator_target(cfg, built, operator)
        options = boot_remote.route_over_tor(monkeypatch, built)
        with boot_remote.running(cfg, built) as qemu:
            boot_remote.await_system_ssh(target, options, qemu)
            prompts = remote_operator.script_prompts(monkeypatch, "y")
            assert remote_operator.run_lim(remote_operator.remote_argv(target, flags)) == 0
            assert any("Reboot" in prompt for prompt in prompts)
            boot_remote.await_reboot(qemu)
        updated = boot_update.export_boot(built)
        assert updated.onion_address == built.onion_address
        harness.boot(cfg, dataclasses.replace(updated, ssh_key_path=new_key))
        assert qemu_config.BOOT_OK_MARKER in updated.serial_log.read_text(errors="replace")
