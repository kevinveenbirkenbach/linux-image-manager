import pytest

from lim.image.security import publickey
from tests.e2e import _ssh_harness
from tests.e2e._ssh_harness import UNLOCK_PHRASE

LOCAL = "127.0.0.1"
LINES = [
    "",
    "restrict,pty ",
    "unknown ",
    'command="echo \\"hi\\"" ',
    'command="date",command="uptime" ',
    'permitopen="bad" ',
    'permitopen="localhost:80",permitopen="[::1]:*" ',
    'permitopen="localhost:0" ',
    'permitopen="localhost:000080" ',
    'permitlisten="008080" ',
    'permitopen="localhost:0065536" ',
    'permitopen="localhost:65536" ',
    'permitopen="::1:80" ',
    'permitlisten="8080" ',
    'permitlisten="bad" ',
    'from="127.0.0.1" ',
    'from="127.0.0.0/8,fe80::/10" ',
    'from="127.*,!10.0.0.0/8" ',
    'from="127.0.0." ',
    'from="127.0.0?" ',
    'from="127.0.0.?" ',
    'from="0::ffff:7f00:1,::1,127.0.0.1" ',
    'from="127.0.0.1",from="127.0.0.1" ',
    'from="127.0.0.1/8" ',
    'from="10.0.0.1/8,127.0.0.1" ',
    'from="127.0.0.0/255.0.0.0" ',
    'from="10.0.0.0/8, 127.0.0.1" ',
    'from="127.0.0.1," ',
    'from="!10.0.0.0/8" ',
    'from="localhost" ',
    'from="" ',
]

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(
        None in (_ssh_harness.SSHD, _ssh_harness.SSH_KEYGEN), reason="needs sshd and ssh-keygen"
    ),
]


def test_lim_takes_the_options_with_which_the_ssh_server_lets_the_owner_in(tmp_path):
    identity = tmp_path / "id"
    key = _ssh_harness.keygen(identity, "ed25519")
    entered, taken = [], []
    for number, line in enumerate(LINES):
        folder = tmp_path / str(number)
        known = ["-o", "StrictHostKeyChecking=no", "-o", f"UserKnownHostsFile={folder / 'known'}"]
        with _ssh_harness.FakeInitramfs(folder, f"{line}{key}", "debian") as server:
            argv = [_ssh_harness.SSH, *known, f"root@{LOCAL}", "true"]
            login = _ssh_harness.hermetic(argv, server.port, identity, "/dev/null")
            done = _ssh_harness.deliver(login, {"HOME": str(tmp_path)}, f"{UNLOCK_PHRASE}\n")
        entered += [line] if done.returncode == 0 else []
        taken += [line] if publickey.holds_one(f"{line}{key}\n") else []
    assert taken == entered
    assert 0 < len(entered) < len(LINES)
