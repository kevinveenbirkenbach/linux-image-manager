import shutil
from pathlib import Path

import pytest

from tests.e2e.qemu import _config as qemu_config
from tests.e2e.qemu import _harness
from tests.e2e.qemu._harness import HarnessConfig
from tests.e2e.qemu.boot import _update as boot_update

REPO_ROOT = Path(__file__).resolve().parents[3]
_MISSING = [tool for tool in boot_update.REQUIRED_TOOLS if shutil.which(tool) is None]

pytestmark = [
    pytest.mark.e2e_vm,
    pytest.mark.e2e_net,
    pytest.mark.skipif(bool(_MISSING), reason=f"QEMU boot-update needs: {', '.join(_MISSING)}"),
]


@pytest.mark.parametrize("flags", [[], ["--rotate-onion"]], ids=["keep-onion", "rotate-onion"])
def test_boot_update_refreshes_tor_unlock_of_a_built_image(tmp_path, flags):
    cfg = HarnessConfig(
        repo_root=REPO_ROOT,
        work_dir=tmp_path / "qemu-boot-update",
        os_family="debian",
        unlock_transport="tor",
        partitioned=True,
        stale_torrc=True,
    )
    with _harness.prepared(cfg) as (ssh_key, net):
        built = _harness.build(cfg, ssh_key, net)
        updated = boot_update.update(built, flags, [])
        assert (updated.onion_address == built.onion_address) is not bool(flags)
        if flags:
            _harness.boot_without(cfg, updated, built.onion_address)
        else:
            _harness.boot(cfg, updated)
        assert qemu_config.BOOT_OK_MARKER in updated.serial_log.read_text(errors="replace")
