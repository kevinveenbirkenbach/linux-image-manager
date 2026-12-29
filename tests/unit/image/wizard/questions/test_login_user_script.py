import os
import shutil
import subprocess
from pathlib import Path

import pytest

from lim.image.session import CHROOT_SCRIPTS_PATH

FIXTURES = Path(__file__).parents[4] / "fixtures/accounts"
LOOK_UPS = ("id", "getent")
RASPBERRY = "id pi 1000\ngetent pi 1000\n"
NOBODY_YET = ""
RENAMING = ["usermod", "usermod", "groupmod"]
ACCESS = ["install", "chmod", "chown", "passwd", "install", "chmod"]
RENAMED = [*RENAMING, *ACCESS]
CREATED = ["useradd", *ACCESS]
KEY = "ssh-ed25519 AAAA"


@pytest.fixture
def homes(tmp_path):
    for user in ("lim-keeper", "operator"):
        (tmp_path / "home" / user / ".ssh").mkdir(parents=True)
    return tmp_path / "home"


@pytest.fixture
def set_up(tmp_path, homes):
    programs = tmp_path / "bin"
    programs.mkdir()
    for names, source in ((LOOK_UPS, "look-up.sh"), ({*RENAMED, *CREATED}, "change.sh")):
        for name in names:
            shutil.copyfile(FIXTURES / source, programs / name)
            (programs / name).chmod(0o755)
    log = tmp_path / "changes"
    log.touch()
    script = (CHROOT_SCRIPTS_PATH / "login-user.sh").read_text().replace("/home/", f"{homes}/")

    def run(user, accounts, failing):
        (tmp_path / "accounts").write_text(accounts)
        done = subprocess.run(
            ["/bin/bash", "-s", "--", user, KEY, str(tmp_path / "sudoers")],
            input=script,
            env={
                "PATH": f"{programs}:{os.environ['PATH']}",
                "ACCOUNTS": str(tmp_path / "accounts"),
                "CHANGES": str(log),
                "FAILING": failing,
            },
            capture_output=True,
            text=True,
            check=False,
        )
        return done, log.read_text().splitlines()

    return run


def _programs(changes):
    return [change.split()[0] for change in changes]


@pytest.mark.parametrize(
    ("accounts", "steps"), [(RASPBERRY, RENAMED), (NOBODY_YET, CREATED)], ids=["pi", "nobody"]
)
def test_the_login_user_gets_the_key_and_sudo(set_up, homes, tmp_path, accounts, steps):
    done, changes = set_up("lim-keeper", accounts, "nothing")
    assert done.returncode == 0, done.stderr
    assert _programs(changes) == steps
    assert (homes / "lim-keeper/.ssh/authorized_keys").read_text() == f"{KEY}\n"
    assert (tmp_path / "sudoers").read_text() == "lim-keeper ALL=(ALL:ALL) ALL\n"


@pytest.mark.parametrize(
    ("failing", "accounts", "steps"),
    [
        *((step, RASPBERRY, RENAMED) for step in sorted(set(RENAMED))),
        ("useradd", NOBODY_YET, CREATED),
    ],
)
def test_a_step_that_fails_ends_the_set_up_with_an_error(set_up, failing, accounts, steps):
    done, changes = set_up("lim-keeper", accounts, failing)
    assert done.returncode != 0
    assert _programs(changes) == steps[: steps.index(failing) + 1]


def test_a_key_that_cannot_be_written_ends_the_set_up_with_an_error(set_up, tmp_path):
    done, changes = set_up("homeless", RASPBERRY, "nothing")
    assert done.returncode != 0
    assert _programs(changes) == [*RENAMING, "install"]
    assert not (tmp_path / "sudoers").exists()


@pytest.mark.parametrize(("user", "number"), [("daemon", 1), ("sshd", 999), ("nobody", 65534)])
def test_an_account_of_the_system_never_becomes_the_login_user(set_up, user, number):
    done, changes = set_up(user, f"{RASPBERRY}id {user} {number}\n", "nothing")
    assert done.returncode != 0
    assert user in done.stderr
    assert changes == []


def test_a_group_of_the_system_with_that_name_stays_as_it_is(set_up, homes):
    done, changes = set_up("operator", f"{RASPBERRY}getent operator 37\n", "nothing")
    assert done.returncode == 0, done.stderr
    assert "groupmod" not in _programs(changes)
    assert f"chown -R operator: {homes}/operator/.ssh" in changes
