import errno
import os
import signal
import subprocess
import sys
from types import SimpleNamespace

import pytest

from lim.core import ui
from lim.core.errors import LimError
from lim.image.initramfs.update import register, remote, remote_target
from lim.image.initramfs.update.remote_target import Connection
from lim.image.security import hostkeys
from tests.unit.image.initramfs._boot_update_image import KEPT_ONION, make_options
from tests.unit.image.initramfs.remote._fakes import (
    pinned_record,
    remote_command,
    remote_mode,
    saved_record,
)


def _connection(home, address):
    return Connection("pi", address, "op", hostkeys.known_hosts_path(home), [])


class TestSshArgv:
    def test_onion_address_goes_through_torsocks_with_the_pinned_system_key(self, tmp_path):
        argv = remote_target.ssh_argv(_connection(tmp_path, KEPT_ONION), ["true"], tty=False)
        assert argv[:2] == ["torsocks", "ssh"]
        assert "StrictHostKeyChecking=yes" in argv
        assert f"HostKeyAlias={hostkeys.system_host_key_alias('pi')}" in argv
        assert f'UserKnownHostsFile="{hostkeys.known_hosts_path(tmp_path)}"' in argv
        assert argv[argv.index("--") + 1] == f"op@{KEPT_ONION}"
        assert "-i" not in argv

    @pytest.mark.parametrize("address", [KEPT_ONION, "192.168.1.5"])
    def test_only_the_pinned_known_hosts_file_decides(self, tmp_path, address):
        argv = remote_target.ssh_argv(_connection(tmp_path, address), ["true"], tty=False)
        assert {
            "GlobalKnownHostsFile=/dev/null",
            f'UserKnownHostsFile="{hostkeys.known_hosts_path(tmp_path)}"',
            "StrictHostKeyChecking=yes",
        } <= set(argv[: argv.index("--")])

    def test_plain_address_connects_without_torsocks(self, tmp_path):
        argv = remote_target.ssh_argv(_connection(tmp_path, "192.168.1.5"), ["true"], tty=False)
        assert argv[0] == "ssh"
        assert "torsocks" not in argv

    def test_command_words_reach_the_remote_shell_quoted(self, tmp_path):
        command = ["tar", "-x", "-C", "/srv/dir with space"]
        argv = remote_target.ssh_argv(_connection(tmp_path, "pi.lan"), command, tty=False)
        assert argv[argv.index("--") + 2 :] == ["tar", "-x", "-C", "'/srv/dir with space'"]

    def test_a_terminal_is_opened_only_on_demand_and_a_pipe_never_read(self, tmp_path, monkeypatch):
        def flags(*, terminal: bool, tty: bool) -> set[str]:
            monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: terminal))
            connection = _connection(tmp_path, "pi.lan")
            return {"-tt", "-n"} & set(remote_target.ssh_argv(connection, ["true"], tty=tty))

        assert flags(terminal=True, tty=True) == {"-tt"}
        assert flags(terminal=False, tty=True) == {"-tt", "-n"}
        assert flags(terminal=True, tty=False) == flags(terminal=False, tty=False) == set()

    @pytest.mark.parametrize("terminal", [True, False])
    def test_sudo_may_ask_for_a_password_only_at_a_terminal(self, tmp_path, monkeypatch, terminal):
        monkeypatch.setattr(ui, "at_a_terminal", lambda: terminal)
        connection = _connection(tmp_path, "pi.lan")
        argv = remote_target.ssh_argv(connection, ["sudo", "reboot"], tty=True)
        asked = ["sudo", "reboot"] if terminal else ["sudo", "-n", "reboot", "</dev/null"]
        assert argv[argv.index("--") + 2 :] == asked


@pytest.mark.parametrize("terminal", [True, False])
def test_the_target_prints_no_colours_without_a_terminal(home, fake_ssh, monkeypatch, terminal):
    pinned_record(home)
    monkeypatch.setattr(ui, "at_a_terminal", lambda: terminal)
    fake_ssh.run_result = (remote.SSH_FAILED, "")
    with pytest.raises(LimError):
        remote.update_remote(make_options(), remote_mode("pi", "pi.lan", "op"))
    [update] = map(remote_command, fake_ssh.streamed)
    assert ("NO_COLOR=1" in update[: update.index("python3")]) is not terminal


class TestSystemPinRefusal:
    def test_record_without_system_pin_is_refused_before_connecting(self, home, fake_ssh):
        saved_record(home, "pi", {"target": KEPT_ONION, "luks_uuid": "disk-a"})
        mode = remote_mode("pi", "pi.lan", "op")
        with pytest.raises(LimError, match="run lim --type boot-update --unlock-target pi once"):
            remote.update_remote(make_options(), mode)
        assert fake_ssh.commands() == []

    def test_pin_of_another_record_does_not_count(self, home, fake_ssh):
        saved_record(home, "pi", {"target": KEPT_ONION, "luks_uuid": "disk-a"})
        known_hosts = hostkeys.known_hosts_path(home)
        known_hosts.parent.mkdir(parents=True, exist_ok=True)
        known_hosts.write_text(f"{hostkeys.host_key_alias('pi')} ssh-ed25519 AAAA\n")
        with pytest.raises(LimError, match="pinned"):
            remote.update_remote(make_options(), remote_mode("pi", "pi.lan", "op"))
        assert fake_ssh.commands() == []

    @pytest.mark.parametrize(
        ("record", "missing"),
        [({"target": KEPT_ONION}, "luks_uuid"), ({"luks_uuid": "disk-a"}, "target")],
    )
    def test_record_without_disk_binding_or_target_is_refused_before_connecting(
        self, home, fake_ssh, record, missing
    ):
        pinned_record(home)
        saved_record(home, "pi", record)
        with pytest.raises(LimError, match=f"lacks the key '{missing}'"):
            remote.update_remote(make_options(), remote_mode("pi", "pi.lan", "op"))
        assert fake_ssh.commands() == []


def test_a_closed_terminal_loses_no_output_of_the_target(monkeypatch):
    def closed(*_args):
        raise OSError(errno.EIO, os.strerror(errno.EIO))

    buffer = SimpleNamespace(write=closed, flush=closed)
    terminal = SimpleNamespace(write=closed, flush=closed, buffer=buffer)
    monkeypatch.setattr(sys, "stdout", terminal)
    printed = remote.runner.stream(["printf", "log\\nresult\\n"], with_errors=False)
    assert printed == (0, "log\nresult\n")


class TestConnectionFailure:
    def test_host_key_mismatch_exits_before_any_file_is_copied(self, home, fake_ssh):
        pinned_record(home)
        fake_ssh.codes["python3"] = remote.SSH_FAILED
        with pytest.raises(LimError, match="host key does not match"):
            remote.update_remote(make_options(), remote_mode("pi", "pi.lan", "op"))
        assert [command[0] for command in fake_ssh.commands()] == ["python3"]
        assert fake_ssh.uploads == []

    def test_a_target_that_gives_no_terminal_gets_no_file(self, home, fake_ssh, monkeypatch):
        def no_terminal(argv, data):
            if "-tt" not in argv:
                return fake_ssh.capture(argv, data)
            return subprocess.CompletedProcess(argv, remote.SSH_FAILED, b"", b"PTY refused")

        pinned_record(home)
        monkeypatch.setattr(remote, "capture", no_terminal)
        with pytest.raises(LimError, match="PTY refused"):
            remote.update_remote(make_options(), remote_mode("pi", "pi.lan", "op"))
        assert fake_ssh.commands() == []

    @pytest.mark.parametrize("code", [remote.SSH_FAILED, -signal.SIGKILL])
    @pytest.mark.parametrize("check", [True, False])
    def test_a_connection_lost_during_an_update_tells_that_the_backup_is_restored(
        self, home, fake_ssh, check, code
    ):
        pinned_record(home)
        fake_ssh.run_result = (code, "")
        with pytest.raises(LimError) as excinfo:
            remote.update_remote(make_options(check=check), remote_mode("pi", "pi.lan", "op"))
        assert ("restores its backup" in str(excinfo.value)) is not check

    @pytest.mark.parametrize("code", [remote.SSH_FAILED, -signal.SIGINT, 1])
    def test_an_update_that_was_stopped_tells_how_to_go_on(self, home, fake_ssh, code):
        pinned_record(home)
        fake_ssh.run_result = (code, "")
        with pytest.raises(LimError) as excinfo:
            remote.update_remote(make_options(), remote_mode("pi", "pi.lan", "op"))
        assert str(excinfo.value).endswith(register.RUN_AGAIN)

    def test_target_without_python3_is_refused_naming_the_package(self, home, fake_ssh):
        pinned_record(home)
        fake_ssh.codes["python3"] = remote.COMMAND_NOT_FOUND
        with pytest.raises(LimError, match="python3 package"):
            remote.update_remote(make_options(), remote_mode("pi", "pi.lan", "op"))
        assert [command[0] for command in fake_ssh.commands()] == ["python3"]

    def test_target_without_yaml_is_refused_naming_both_packages(self, home, fake_ssh):
        pinned_record(home)
        fake_ssh.codes["python3"] = 1
        with pytest.raises(LimError, match=r"python3-yaml .* python-yaml"):
            remote.update_remote(make_options(), remote_mode("pi", "pi.lan", "op"))
        assert [command[0] for command in fake_ssh.commands()] == ["python3"]
        assert fake_ssh.uploads == []
