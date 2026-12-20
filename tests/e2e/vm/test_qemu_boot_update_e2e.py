import dataclasses
import math
import shutil
import time
from pathlib import Path

import pytest

from tests.e2e.qemu import config as qemu_config
from tests.e2e.qemu import harness
from tests.e2e.qemu.boot import update as boot_update
from tests.e2e.qemu.harness import HarnessConfig

REPO_ROOT = Path(__file__).resolve().parents[3]
_REQUIRED = [
    qemu_config.qemu_binary("x86_64"),
    "debootstrap",
    "cryptsetup",
    "tor",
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
    with harness.prepared(cfg) as (ssh_key, net):
        built = harness.build(cfg, ssh_key, net)
        updated = boot_update.update(built, flags, [])
        assert (updated.onion_address == built.onion_address) is not bool(flags)
        started = time.monotonic()
        harness.boot(cfg, updated)
        unlocked_in = time.monotonic() - started
        assert qemu_config.BOOT_OK_MARKER in updated.serial_log.read_text(errors="replace")
        if flags:
            old_address = dataclasses.replace(updated, onion_address=built.onion_address)
            with pytest.raises(RuntimeError, match="Boot-ok marker never appeared"):
                harness.boot_within(cfg, old_address, math.ceil(2 * unlocked_in))
