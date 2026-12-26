import os
import re
import signal

import pytest

from lim import cli
from lim.core import runner, system, ui
from lim.core.errors import LimError
from lim.image.security import hostkeys, remote_unlock, unlock

ONION = "x.onion"
SAVED = [("pi", {"target": ONION}), ("box", {"target": "10.0.0.3", "unlock_command": "unlock it"})]
ASKS = "Enter passphrase for /dev/mmcblk0p2: \r\n"
WRONG = "No key available with this passphrase.\r\n"
ARCH_DONE = "killall: bad signal name '-quiet'\r\n"
DEBIAN_DONE = "cryptsetup: cryptroot set up successfully\r\n"


class TestBuildUnlockArgv:
    def test_onion_wraps_torsocks_and_runs_cryptroot_unlock(self):
        argv = remote_unlock.build_unlock_argv("abc.onion", "/k/id", "cryptroot-unlock", "boot.pi")
        assert argv[0] == "torsocks"
        assert "root@abc.onion" in argv
        assert argv[argv.index("-i") + 1] == "/k/id"
        assert argv[-1] == "cryptroot-unlock"
        assert "-t" in argv

    def test_direct_target_is_plain_ssh(self):
        argv = remote_unlock.build_unlock_argv("192.168.1.5", "", "", "boot.192.168.1.5")
        assert "torsocks" not in argv
        assert argv[-1] == "root@192.168.1.5"
        assert "-t" not in argv
        assert "-i" not in argv

    def test_host_key_is_checked_against_the_pinned_alias_only(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        argv = remote_unlock.build_unlock_argv("a.onion", "", "", "boot.pi")
        assert {
            "HostKeyAlias=boot.pi",
            f'UserKnownHostsFile="{tmp_path / hostkeys.KNOWN_HOSTS_SUBPATH}"',
            "GlobalKnownHostsFile=/dev/null",
            "StrictHostKeyChecking=yes",
        } <= set(argv[: argv.index("--")])

    def test_recorded_option_shaped_command_never_reaches_ssh_options(self):
        argv = remote_unlock.build_unlock_argv("10.0.0.9", "", "-oProxyCommand=touch x", "boot.pi")
        assert argv[argv.index("--") + 1 :] == ["root@10.0.0.9", "-oProxyCommand=touch x"]


@pytest.fixture
def device(tmp_path, monkeypatch):
    connections = []
    result = {"code": 1, "output": ASKS}

    def stream(argv, *, with_errors):
        connections.append(argv)
        result["with_errors"] = with_errors
        return result["code"], result["output"]

    monkeypatch.setenv("HOME", str(tmp_path))
    known_hosts = tmp_path / hostkeys.KNOWN_HOSTS_SUBPATH
    known_hosts.parent.mkdir(parents=True)
    known_hosts.write_text(
        "".join(f"boot.{name} ecdsa-sha2-nistp256 AAAAE2VjZHNh\n" for name in ("pi", "box", "lab"))
    )
    monkeypatch.setattr(unlock, "load_records", lambda: SAVED)
    monkeypatch.setattr(runner, "stream", stream)
    monkeypatch.setattr(system, "require_tools", lambda *_names: None)
    result["connections"] = connections
    return result


def test_saved_device_reached_by_ip_keeps_its_pinned_key(answers, device):
    answers("1", "10.0.0.9")
    remote_unlock.remote_unlock()
    [ssh] = device["connections"]
    assert "HostKeyAlias=boot.pi" in ssh
    assert ssh[-1] == "root@10.0.0.9"


@pytest.mark.parametrize("unknown", ["0", "3", "-1", "pi", "1.", "²"])
def test_a_number_outside_the_list_is_asked_again(answers, device, unknown):
    answers(unknown, "2", "")
    device["code"] = 0
    remote_unlock.remote_unlock()
    assert "HostKeyAlias=boot.box" in device["connections"][0]


def test_a_typed_address_without_a_pinned_key_is_refused_before_the_next_question(answers, device):
    answers("", "10.0.0.9")
    with pytest.raises(LimError, match="No host key is pinned"):
        remote_unlock.remote_unlock()
    assert device["connections"] == []


def test_a_pipe_sees_the_name_of_a_saved_device_without_a_pin(answers, device, monkeypatch):
    answers("1")
    monkeypatch.setattr(ui, "at_a_terminal", lambda: False)
    monkeypatch.setattr(unlock, "load_records", lambda: [("attic", {"target": "10.0.0.9"})])
    with pytest.raises(LimError, match="No host key is pinned for attic"):
        remote_unlock.remote_unlock()
    assert device["connections"] == []


def test_a_typed_name_with_a_pinned_key_is_unlocked(answers, device, tmp_path):
    key = tmp_path / "id"
    key.touch()
    device["code"] = 0
    answers("", "", "lab", str(tmp_path / "missing"), str(tmp_path), str(key), "y")
    remote_unlock.remote_unlock()
    [ssh] = device["connections"]
    assert ssh[ssh.index("-i") + 1] == str(key)
    assert ssh[-2:] == ["root@lab", remote_unlock.DEBIAN_COMMAND]


@pytest.mark.parametrize("lines", [("1", "horse"), ("1", "a horse."), ("", "horse.battery")])
def test_a_piped_secret_in_the_line_of_the_address_is_not_shown(
    answers, device, monkeypatch, capsys, lines
):
    answers(*lines)
    monkeypatch.setattr(ui, "at_a_terminal", lambda: False)
    with pytest.raises(SystemExit):
        cli.main(["--type", "remote-unlock", "--auto-confirm"])
    assert lines[1] not in capsys.readouterr().out
    assert device["connections"] == []


@pytest.mark.parametrize("address", ["", "10.0.0.9", "fe80::1%eth0", "pi", "pi.lan", ONION])
def test_a_piped_address_of_a_saved_device_is_used(answers, device, monkeypatch, address):
    answers("1", address)
    monkeypatch.setattr(ui, "at_a_terminal", lambda: False)
    remote_unlock.remote_unlock()
    assert device["connections"][0][-1] == f"root@{address or ONION}"


DEVICES = {"arch": "1", "debian": "2"}
UNLOCKED = {
    "arch": ("arch", 1, ASKS + ARCH_DONE),
    "arch with a silent killall": ("arch", 1, ASKS),
    "arch without a terminal": ("arch", 1, ARCH_DONE),
    "arch that closes the connection": ("arch", 255, ASKS + ARCH_DONE),
    "arch that stops plymouth": ("arch", 0, ASKS),
    "arch at the second try": ("arch", 1, ASKS + WRONG + ASKS + ARCH_DONE),
    "debian": ("debian", 0, DEBIAN_DONE),
    "debian that closes the connection": ("debian", 255, DEBIAN_DONE),
}
LOCKED = {
    "arch, wrong passphrase": ("arch", 0, (ASKS + WRONG) * 3),
    "arch, stopped at the question": ("arch", 130, ASKS),
    "arch, cut at the question": ("arch", 255, ASKS),
    "arch, silent": ("arch", 0, ""),
    "arch, wrong passphrase without a terminal": ("arch", 0, WRONG),
    "arch, killall before a new question": ("arch", 0, ASKS + ARCH_DONE + ASKS + WRONG),
    "arch, end of input at the question": ("arch", 1, ASKS + "Nothing to read on input.\r\n"),
    "arch, no question": ("arch", 1, "encryption bootup not succeeded. please wait!\r\n"),
    "debian, wrong passphrase": ("debian", 1, WRONG),
    "debian, one disk of two": ("debian", 1, DEBIAN_DONE),
    "debian, cut": ("debian", 255, ""),
    "no connection": ("arch", 255, ""),
}


def _unlock(answers, device, case):
    kind, device["code"], device["output"] = case
    answers(DEVICES[kind], "")
    with pytest.raises(SystemExit) as ended:
        cli.main(["--type", "remote-unlock", "--auto-confirm"])
    return ended.value.code


@pytest.mark.parametrize("case", UNLOCKED.values(), ids=UNLOCKED.keys())
def test_an_unlocked_device_is_a_success(answers, device, capsys, case):
    kind, device["code"], device["output"] = case
    answers(DEVICES[kind], "")
    cli.main(["--type", "remote-unlock", "--auto-confirm"])
    assert "[SUCCESS]" in capsys.readouterr().out


@pytest.mark.parametrize("case", LOCKED.values(), ids=LOCKED.keys())
def test_a_device_that_stays_locked_is_a_failure(answers, device, capsys, case):
    assert _unlock(answers, device, case) == 1
    said = capsys.readouterr().out
    assert "[ERROR]" in said
    assert "[SUCCESS]" not in said


@pytest.mark.usefixtures("device")
def test_only_a_way_through_tor_needs_torsocks(answers, fake_runner):
    answers("1", "10.0.0.9", "1", "")
    remote_unlock.remote_unlock()
    assert fake_runner.required == ["ssh"]
    remote_unlock.remote_unlock()
    assert fake_runner.required == ["ssh", "ssh", "torsocks"]


@pytest.mark.parametrize(("kind", "terminal"), [("arch", True), ("arch", False), ("debian", False)])
def test_lim_reads_the_errors_only_where_the_answer_is(
    answers, device, monkeypatch, kind, terminal
):
    monkeypatch.setattr(ui, "at_a_terminal", lambda: terminal)
    answers(DEVICES[kind], "")
    _, device["code"], device["output"] = UNLOCKED[kind]
    remote_unlock.remote_unlock()
    assert device["with_errors"] is (kind == "arch" and not terminal)


@pytest.mark.parametrize(("asked", "advice"), [("", "device is on"), (ASKS, "ended before pi")])
def test_a_connection_that_never_was_and_one_that_ended_differ(answers, device, asked, advice):
    device["code"], device["output"] = 255, asked
    answers("1", "")
    with pytest.raises(LimError, match=advice):
        remote_unlock.remote_unlock()


@pytest.mark.usefixtures("device")
@pytest.mark.parametrize(
    ("picked", "advice"),
    [("1", remote_unlock.TO_A_NEW_KEY), ("", remote_unlock.TO_THE_LIST)],
)
def test_a_missing_pin_names_a_way_out_that_fits(answers, monkeypatch, tmp_path, picked, advice):
    monkeypatch.setenv("HOME", str(tmp_path / "without pins"))
    answers(picked, "pi")
    with pytest.raises(LimError, match=re.escape(advice)):
        remote_unlock.remote_unlock()


@pytest.mark.usefixtures("quiet_signals")
def test_a_stop_waits_for_the_answer_of_the_device(answers, device, monkeypatch):
    answered = []

    def stream(*_argv, **_options):
        os.kill(os.getpid(), signal.SIGTERM)
        answered.append(device["output"])
        return 1, ASKS

    monkeypatch.setattr(runner, "stream", stream)
    answers("1", "")
    with system.on_stop(system.interrupt), pytest.raises(KeyboardInterrupt):
        remote_unlock.remote_unlock()
    assert answered == [ASKS]


@pytest.mark.usefixtures("device")
@pytest.mark.parametrize("terminal", [True, False])
def test_only_a_device_that_asks_is_said_to_ask(answers, monkeypatch, capsys, terminal):
    monkeypatch.setattr(ui, "at_a_terminal", lambda: terminal)
    answers("1", "")
    remote_unlock.remote_unlock()
    assert ("as soon as the device asks" in capsys.readouterr().out) is terminal
