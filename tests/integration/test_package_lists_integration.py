import subprocess
from pathlib import Path

import pytest

from tests.integration import _container

REPO_ROOT = Path(__file__).resolve().parents[2]
IMAGE = "debian:trixie"
SCRIPT = "tests/integration/fixtures/package-lists.sh"
TIMEOUT = 600

pytestmark = [
    pytest.mark.e2e_docker,
    pytest.mark.skipif(_container.DOCKER is None, reason="needs docker"),
]


def test_debian_13_verifies_its_package_lists_and_only_the_signed_text():
    command = [_container.DOCKER, "run", "--rm", "-e", "PYTHONDONTWRITEBYTECODE=1"]
    command += ["-v", f"{REPO_ROOT}:/src:ro", "-w", "/src", IMAGE, "bash", SCRIPT]
    done = subprocess.run(command, capture_output=True, text=True, timeout=TIMEOUT, check=False)
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines() == [
        "GENUINE True",
        "SURROUNDED True False",
        "CHANGED False False",
    ], done.stderr
