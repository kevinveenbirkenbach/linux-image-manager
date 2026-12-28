import os
import shlex
import stat
import subprocess
from pathlib import Path

import pytest

from lim.image.session import chroot_run, chroot_script
from lim.image.wizard import SUDOERS_DROP_IN
from tests.e2e import _ssh_harness
from tests.e2e.image import _answers, _prerequisites
from tests.e2e.image.guided import _guided_build
from tests.e2e.image.guided.raspios import _rules as rules
from tests.e2e.image.source import _raspios as raspios

pytestmark = [pytest.mark.e2e_root, _prerequisites.root_tools(), _prerequisites.raspberry_chroot()]

SEARCH_PATH = "PATH=/usr/sbin:/usr/bin:/sbin:/bin"
SSHD_RULES = Path(_prerequisites.__file__).with_name("fixtures") / "sshd-rules.sh"
LOGIN_RULES = (
    "pubkeyauthentication",
    "authenticationmethods",
    "passwordauthentication",
    "kbdinteractiveauthentication",
)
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


def _logins(folder, host_key, user):
    argv = ["unshare", "--mount", "bash", str(SSHD_RULES), str(folder), str(host_key), user]
    shown = subprocess.run(argv, check=True, stdout=subprocess.PIPE, text=True).stdout
    rules_of_user = dict(line.lower().split(" ", 1) for line in shown.splitlines() if " " in line)
    return [rules_of_user[name] for name in LOGIN_RULES]


@pytest.mark.skipif(_ssh_harness.SSHD is None, reason="needs sshd (openssh-server)")
def test_ssh_takes_the_key_and_no_password_from_every_user(chroot, tmp_path):
    config, host_key = chroot / "etc/ssh/sshd_config", tmp_path / "host"
    _ssh_harness.keygen(host_key, "ed25519")
    more = config.with_name("sshd_config.d") / "more.conf"
    more.parent.mkdir(exist_ok=True)
    more.write_text("Include nested.conf\nKbdInteractiveAuthentication yes\n")
    config.with_name("nested.conf").write_text(
        "Match User pi\nAuthenticationMethods publickey,password\nPasswordAuthentication yes\n"
        "Match User other\nPubkeyAuthentication no\n"
    )
    config.write_text(
        '"Include" "sshd_config.d/*.conf"\nMatch User guest\nPasswordAuthentication yes\n'
    )
    assert _logins(config.parent, host_key, "pi") == ["yes", "publickey,password", "yes", "yes"]
    for _ in range(2):
        chroot_script(chroot, "ssh-key-only.sh")
        for user in ("pi", "guest", "other", "somebody"):
            assert _logins(config.parent, host_key, user) == ["yes", "publickey", "no", "no"]


def test_an_ssh_server_that_knows_no_include_gets_its_one_file_changed(chroot):
    config = chroot / "etc/ssh/sshd_config"
    config.write_text(
        "#PasswordAuthentication yes\nSkeyAuthentication yes\n"
        'Match User guest\n\tpasswordauthentication=yes\n"PubkeyAuthentication" no\n'
        "AuthenticationMethods publickey,password\n"
    )
    config.chmod(0o640)
    for _ in range(2):
        chroot_script(chroot, "ssh-key-only.sh")
        assert config.read_text() == (
            "PubkeyAuthentication yes\nAuthenticationMethods publickey\n"
            "PasswordAuthentication no\nChallengeResponseAuthentication no\n"
            "#PasswordAuthentication yes\nSkeyAuthentication no\n"
            'Match User guest\n\tpasswordauthentication no\n"PubkeyAuthentication" yes\n'
            "AuthenticationMethods publickey\n"
        )
        assert stat.S_IMODE(config.stat().st_mode) == 0o640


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
