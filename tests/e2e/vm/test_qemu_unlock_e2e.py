import os
import platform
import shutil
from pathlib import Path

import pytest

from tests.e2e.qemu import _builder
from tests.e2e.qemu import _config as qemu_config
from tests.e2e.qemu._harness import HarnessConfig, run

REPO_ROOT = Path(__file__).resolve().parents[3]

_ARCH = os.environ.get("LIM_E2E_ARCH", "x86_64")  # nocheck: clean.default-value -- optional knob
_OS = os.environ.get("LIM_E2E_OS", "arch")  # nocheck: clean.default-value -- optional knob
_TRANSPORT = os.environ.get(
    "LIM_E2E_TRANSPORT",
    "direct",  # nocheck: clean.default-value -- optional knob; tor is the opt-in transport
)
_BUILDER = _builder.choose_builder(_OS, has_pacstrap=shutil.which("pacstrap") is not None)
_REQUIRED = [
    qemu_config.qemu_binary(_ARCH),
    *_builder.required_build_tools(_OS, _ARCH, _BUILDER, platform.machine()),
    "ssh",
    "ssh-keygen",
]
if _TRANSPORT == "tor":
    _REQUIRED += ["tor", "ncat"]
_MISSING = [tool for tool in _REQUIRED if shutil.which(tool) is None]

pytestmark = [
    pytest.mark.e2e_vm,
    *([pytest.mark.e2e_net] if _TRANSPORT == "tor" else []),
    pytest.mark.skipif(
        bool(_MISSING),
        reason=f"QEMU unlock cell {_OS}/{_ARCH}/{_TRANSPORT} needs: {', '.join(_MISSING)}",
    ),
]


def test_full_build_boot_and_unlock(tmp_path):
    chutney_path = os.environ.get("CHUTNEY_PATH")
    cfg = HarnessConfig(
        repo_root=REPO_ROOT,
        work_dir=tmp_path / "qemu-e2e",
        arch=_ARCH,
        os_family=_OS,
        unlock_transport=_TRANSPORT,
        builder=_BUILDER,
        chutney_path=Path(chutney_path) if chutney_path else None,
    )

    spec = run(cfg)

    serial = spec.serial_log.read_text(errors="replace")
    assert qemu_config.BOOT_OK_MARKER in serial
