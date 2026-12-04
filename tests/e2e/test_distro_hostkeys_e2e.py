import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKER = shutil.which("docker")
_TIMEOUT = 900

pytestmark = pytest.mark.skipif(
    DOCKER is None or os.environ.get("LIM_E2E_DOCKER") != "1",
    reason="needs docker and LIM_E2E_DOCKER=1 (pulls images, installs packages)",
)

ARCH_SCRIPT = "tests/e2e/fixtures/hostkeys/arch.sh"
DEBIAN_SCRIPT = "tests/e2e/fixtures/hostkeys/debian.sh"


def _keys(output: str, prefix: str) -> set[str]:
    return {" ".join(line.split()[1:3]) for line in output.splitlines() if line.startswith(prefix)}


@pytest.mark.parametrize(
    ("image", "script"),
    [
        ("archlinux:latest", ARCH_SCRIPT),
        ("debian:bookworm", DEBIAN_SCRIPT),
        ("debian:trixie", DEBIAN_SCRIPT),
    ],
    ids=["arch", "bookworm", "trixie"],
)
def test_pinned_keys_equal_the_keys_dropbear_serves(image, script):
    result = subprocess.run(
        [
            DOCKER,
            "run",
            "--rm",
            "-e",
            "PYTHONDONTWRITEBYTECODE=1",
            "-v",
            f"{REPO_ROOT}:/src:ro",
            "-w",
            "/src",
            image,
            "bash",
            script,
        ],
        capture_output=True,
        text=True,
        timeout=_TIMEOUT,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    served = _keys(result.stdout, "SERVED ")
    pinned = _keys(result.stdout, "PINNED ")
    assert served, f"dropbear served no key:\n{result.stdout}{result.stderr}"
    assert pinned == served, result.stdout
