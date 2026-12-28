import os
import shlex
import stat
import subprocess

import pytest

from lim.image.session import chroot_run, chroot_script
from lim.image.wizard import SUDOERS_DROP_IN
from tests.e2e.image import _answers, _prerequisites
from tests.e2e.image.guided import _guided_build
from tests.e2e.image.guided.raspios import _rules as rules
from tests.e2e.image.source import _raspios as raspios

pytestmark = [pytest.mark.e2e_root, _prerequisites.root_tools(), _prerequisites.raspberry_chroot()]

SEARCH_PATH = "PATH=/usr/sbin:/usr/bin:/sbin:/bin"
DEVICES = {"null": (1, 3), "urandom": (1, 9)}


@pytest.fixture(scope="module")
def pristine(tmp_path_factory):
    return raspios.root_tree(tmp_path_factory.mktemp("stand-in") / "root", b"")


@pytest.fixture
def chroot(pristine, tmp_path):
    subprocess.run(["cp", "-a", str(pristine), str(tmp_path / "root")], check=True)
    for device, numbers in DEVICES.items():
        os.mknod(tmp_path / "root/dev" / device, stat.S_IFCHR | 0o600, os.makedev(*numbers))
    return tmp_path / "root"


@pytest.mark.parametrize("name", rules.SCENARIOS)
def test_a_stand_in_keeps_the_rules_of_the_real_program(chroot, name):
    scenario = rules.SCENARIOS[name]
    for path, content in scenario.files.items():
        (chroot / path).write_text(content)
    if name in rules.FAILING_HOOKS:
        raspios.add_failing_hook(chroot, rules.FAILING_HOOKS[name])
    for call in scenario.calls:
        done = subprocess.run(
            ["chroot", str(chroot), "/usr/bin/env", SEARCH_PATH, *shlex.split(call.command)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )
        assert (done.returncode, call.says in done.stdout) == (call.code, True), done.stdout


def test_a_rule_for_one_user_does_not_count_as_a_rule_for_all(chroot):
    config = chroot / "etc/ssh/sshd_config"
    old = "PasswordAuthentication yes\nMatch User guest\nPasswordAuthentication no\n"
    config.write_text(old)
    for _ in range(2):
        chroot_script(chroot, "ssh-key-only.sh")
        new = "PasswordAuthentication no\nChallengeResponseAuthentication no\n"
        assert config.read_text() == new + old


def test_an_image_without_a_first_user_gets_the_login_user(chroot):
    chroot_run(chroot, ["userdel", "-r", "pi"])
    chroot_script(
        chroot, "login-user.sh", _answers.LOGIN_USER, _guided_build.PUBLIC_KEY, SUDOERS_DROP_IN
    )
    users = (chroot / "etc/passwd").read_text().splitlines()
    [user] = [line.split(":") for line in users if line.startswith(f"{_answers.LOGIN_USER}:")]
    assert user[5:] == [f"/home/{_answers.LOGIN_USER}", "/bin/bash"]
    keys = chroot / user[5].lstrip("/") / ".ssh/authorized_keys"
    assert _guided_build.PUBLIC_KEY in keys.read_text()
    assert keys.stat().st_uid == int(user[2])
