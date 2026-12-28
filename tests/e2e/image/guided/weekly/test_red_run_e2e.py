import os
import subprocess
import sys

import pytest

from tests.e2e._dialog import REPO_ROOT
from tests.e2e.image import _answers, _prerequisites
from tests.e2e.image.guided.weekly import _red_runs, _stand_in

pytestmark = [
    pytest.mark.e2e_root,
    _prerequisites.root_tools(),
    _prerequisites.raspberry_chroot(),
    _prerequisites.cross_arch_ready(),
]

SECRETS = {
    "the passphrase": _answers.LUKS_PHRASE,
    "the login password": _answers.LOGIN_PHRASE,
    "a private key of the stand-in": _stand_in.PRIVATE_KEY,
    "a private key of OpenSSH": "PRIVATE KEY",
}


def _log(name: str) -> str:
    chosen = ["-m", "e2e_root", f"{_red_runs.__file__}::{name}"]
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-v", "-s", *chosen],
        cwd=REPO_ROOT,
        env={**os.environ, "CI": "true"},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    assert done.returncode == pytest.ExitCode.TESTS_FAILED
    return done.stdout


@pytest.mark.parametrize(
    ("name", "cause"),
    [
        ("a_tool_of_the_image_fails", "the step 'Rebuilding the initramfs (mkinitcpio)'"),
        ("a_question_never_comes", "the step 'Path to your SSH public key"),
        ("a_question_of_a_pi_never_comes", "the step 'Path to your SSH public key"),
        ("the_disk_has_another_passphrase", "does not open with the passphrase given to lim"),
        ("the_disk_does_not_open_a_second_time", "'cryptsetup', 'open'"),
        ("the_initramfs_holds_another_host_key", "does not hold the pinned host key ssh-rsa"),
    ],
)
def test_the_log_of_a_red_run_names_the_cause_and_holds_no_secret(name, cause):
    log = _log(f"test_{name}")
    assert [secret for secret, text in SECRETS.items() if text in log] == []
    [error] = [line for line in log.splitlines() if line.startswith("E ")]
    assert cause in error
