import os
import shutil
from pathlib import Path

import pytest

from lim import cli
from lim.image.security import hostkeys
from tests.unit.image.initramfs.remote._fakes import saved_record

FAKE_SSH = Path(__file__).parents[3] / "fixtures/ssh.sh"
REACHED = {"x.onion.": "x.onion", "X.Onion.": "X.Onion", "x.onion": "x.onion", "pi.lan.": "pi.lan."}


@pytest.fixture
def ssh_log(home, tmp_path, monkeypatch):
    tools, log = tmp_path / "bin", tmp_path / "ssh.log"
    tools.mkdir()
    for tool in ("ssh", "torsocks"):
        shutil.copyfile(FAKE_SSH, tools / tool)
        (tools / tool).chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SSH_LOG", str(log))
    saved_record(home, "pi", {"target": "10.0.0.3", "luks_uuid": "disk-a", "unlock_command": "u"})
    aliases = [
        alias(name)
        for name in ("pi", *REACHED.values())
        for alias in (hostkeys.host_key_alias, hostkeys.system_host_key_alias)
    ]
    hostkeys.known_hosts_path(home).write_text(
        "".join(f"{alias} ssh-ed25519 AAAA\n" for alias in aliases)
    )
    return log


def _logins(log):
    return {word for word in log.read_text().splitlines() if "@" in word}


@pytest.mark.parametrize("typed", REACHED)
def test_boot_update_hands_ssh_an_onion_address_without_its_end_dot(ssh_log, typed):
    remote = ["--remote", "pi", "--address", typed, "--remote-user", "op"]
    with pytest.raises(SystemExit):
        cli.main(["--type", "boot-update", "--auto-confirm", *remote])
    assert _logins(ssh_log) == {f"op@{REACHED[typed]}"}


@pytest.mark.parametrize("typed", REACHED)
@pytest.mark.parametrize(("picked", "key_and_system"), [("1", ()), ("", ("", "y"))])
def test_remote_unlock_hands_ssh_an_onion_address_without_its_end_dot(
    answers, ssh_log, typed, picked, key_and_system
):
    answers(picked, typed, *key_and_system)
    cli.main(["--type", "remote-unlock", "--auto-confirm"])
    assert _logins(ssh_log) == {f"root@{REACHED[typed]}"}
