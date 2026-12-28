import dataclasses
import shutil
from pathlib import Path

import pytest

from tests.e2e import _ssh_harness
from tests.e2e.fixtures import remote_operator
from tests.e2e.qemu import _config as qemu_config
from tests.e2e.qemu import _harness
from tests.e2e.qemu._harness import HarnessConfig
from tests.e2e.qemu.boot import _remote as boot_remote
from tests.e2e.qemu.boot import _update as boot_update

REPO_ROOT = Path(__file__).resolve().parents[3]
LOGIN = "lim-op"
_MISSING = [
    tool for tool in [*boot_update.REQUIRED_TOOLS, "torsocks"] if shutil.which(tool) is None
]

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
    _ssh_harness.keygen(new_key, "ed25519")
    flags = ["--authorized-key", f"{new_key}.pub", "--replace-authorized-keys"]
    with _harness.prepared(cfg) as (ssh_key, net):
        built = _harness.build(cfg, ssh_key, net)
        operator = remote_operator.operator(tmp_path / "home", monkeypatch)
        target = boot_remote.operator_target(cfg, built, operator)
        options = boot_remote.route_over_tor(monkeypatch, built)
        with boot_remote.running(cfg, built) as qemu:
            boot_remote.await_system_ssh(built, target, options, qemu)
            prompts = remote_operator.script_prompts(monkeypatch, "y")
            assert remote_operator.run_lim(remote_operator.remote_argv(target, flags)) == 0
            assert any("Reboot" in prompt for prompt in prompts)
            boot_remote.await_reboot(qemu)
        updated = boot_update.export_boot(built)
        assert updated.onion_address == built.onion_address
        _harness.boot(cfg, dataclasses.replace(updated, ssh_key_path=new_key))
        assert qemu_config.BOOT_OK_MARKER in updated.serial_log.read_text(errors="replace")
