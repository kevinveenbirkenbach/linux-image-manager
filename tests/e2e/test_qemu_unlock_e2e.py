import os
import shutil
from pathlib import Path

import pytest

from tests.e2e.qemu import config as qemu_config
from tests.e2e.qemu.harness import HarnessConfig, run

REPO_ROOT = Path(__file__).resolve().parents[2]

_ARCH = os.environ.get("LIM_E2E_ARCH", "x86_64")  # nocheck: clean.default-value -- optional knob
_OS = os.environ.get("LIM_E2E_OS", "arch")  # nocheck: clean.default-value -- optional knob
_TRANSPORT = os.environ.get(
    "LIM_E2E_TRANSPORT",
    "direct",  # nocheck: clean.default-value -- optional knob; tor is the opt-in transport
)
_BUILD_TOOL = {"arch": "pacstrap", "debian": "debootstrap"}
_REQUIRED = [
    qemu_config.qemu_binary(_ARCH),
    _BUILD_TOOL[_OS],
    "cryptsetup",
    "ssh",
]
if _TRANSPORT == "tor":
    _REQUIRED += ["tor", "ncat"]


def _missing_tools() -> list[str]:
    return [tool for tool in _REQUIRED if shutil.which(tool) is None]


pytestmark = pytest.mark.skipif(
    os.environ.get("LIM_E2E_QEMU") != "1" or bool(_missing_tools()),
    reason=(
        "needs LIM_E2E_QEMU=1 and " + ", ".join(_REQUIRED) + " (build stage needs root; slow)."
    ),
)


def test_full_build_boot_and_unlock(tmp_path):
    chutney_path = os.environ.get("CHUTNEY_PATH")
    cfg = HarnessConfig(
        repo_root=REPO_ROOT,
        work_dir=tmp_path / "qemu-e2e",
        arch=_ARCH,
        os_family=_OS,
        unlock_transport=_TRANSPORT,
        chutney_path=Path(chutney_path) if chutney_path else None,
    )

    spec = run(cfg)

    serial = spec.serial_log.read_text(errors="replace")
    assert qemu_config.BOOT_OK_MARKER in serial
