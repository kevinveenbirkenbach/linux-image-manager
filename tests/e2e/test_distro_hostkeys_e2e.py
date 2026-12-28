import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKER = shutil.which("docker")
_TIMEOUT = 900

pytestmark = [
    pytest.mark.e2e_docker,
    pytest.mark.skipif(DOCKER is None, reason="needs docker"),
]

ARCH_SCRIPT = "tests/e2e/fixtures/hostkeys/arch.sh"
DEBIAN_SCRIPT = "tests/e2e/fixtures/hostkeys/debian.sh"
DEFERRAL_SCRIPT = "tests/e2e/fixtures/deferral/debian.sh"
BOUNDARY = "=== lim no longer defers ==="
SERVE_PORT = "2222"
INITRAMFS_BUILD = "update-initramfs: Generating"


def _keys(output: str, prefix: str) -> set[str]:
    return {" ".join(line.split()[1:3]) for line in output.splitlines() if line.startswith(prefix)}


def _run_in(image: str, *script: str) -> str:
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
            *script,
        ],
        capture_output=True,
        text=True,
        timeout=_TIMEOUT,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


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
    output = _run_in(image, script, SERVE_PORT)
    served = _keys(output, "SERVED ")
    pinned = _keys(output, "PINNED ")
    assert served, f"dropbear served no key:\n{output}"
    assert pinned == served, output


@pytest.mark.parametrize("image", ["debian:bookworm", "debian:trixie"])
def test_packages_build_no_initramfs_while_lim_defers_it(image):
    deferred, normal = _run_in(image, DEFERRAL_SCRIPT, BOUNDARY).split(BOUNDARY)
    assert "Setting up cryptsetup-initramfs" in deferred, deferred
    assert deferred.count(INITRAMFS_BUILD) == 0, deferred
    assert normal.count(INITRAMFS_BUILD) > 0, normal
