import errno
import os
import shutil
import signal
import subprocess
import sys
from types import SimpleNamespace

import pytest

from lim.core.errors import LimError
from lim.image.initramfs.update import remote, remote_target
from lim.image.initramfs.update.remote_target import Connection
from lim.image.security import hostkeys
from tests.unit.image.initramfs.boot_update_image import KEPT_ONION, make_options
from tests.unit.image.initramfs.remote.fakes import (
    pinned_record,
    remote_mode,
    saved_record,
)


def _connection(home, address):
    return Connection("pi", address, "op", hostkeys.known_hosts_path(home))


class TestSshArgv:
    def test_onion_address_goes_through_torsocks_with_the_pinned_system_key(self, tmp_path):
        argv = remote_target.ssh_argv(_connection(tmp_path, KEPT_ONION), ["true"], tty=False)
        assert argv[:2] == ["torsocks", "ssh"]
        assert "StrictHostKeyChecking=yes" in argv
        assert f"HostKeyAlias={hostkeys.system_host_key_alias('pi')}" in argv
        assert f"UserKnownHostsFile={hostkeys.known_hosts_path(tmp_path)}" in argv
        assert argv[argv.index("--") + 1] == f"op@{KEPT_ONION}"
        assert "-i" not in argv

    @pytest.mark.parametrize("address", [KEPT_ONION, "192.168.1.5"])
    def test_only_the_pinned_known_hosts_file_decides(self, tmp_path, address):
        argv = remote_target.ssh_argv(_connection(tmp_path, address), ["true"], tty=False)
        assert {
            "GlobalKnownHostsFile=/dev/null",
            f"UserKnownHostsFile={hostkeys.known_hosts_path(tmp_path)}",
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

    def test_tty_is_requested_only_on_demand(self, tmp_path):
        connection = _connection(tmp_path, "pi.lan")
        assert "-t" in remote_target.ssh_argv(connection, ["true"], tty=True)
        assert "-t" not in remote_target.ssh_argv(connection, ["true"], tty=False)

    def test_a_connection_that_falls_silent_ends_by_itself(self, tmp_path):
        ssh, *rest = remote_target.ssh_argv(_connection(tmp_path, "pi.lan"), ["true"], tty=True)
        shown = subprocess.run(
            [shutil.which(ssh), "-G", "-F", "none", *rest],
            stdout=subprocess.PIPE,
            text=True,
            check=True,
        ).stdout
        settings = dict(line.split(" ", 1) for line in shown.splitlines())
        assert int(settings["serveraliveinterval"]) > 0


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

    monkeypatch.setattr(
        sys, "stdout", SimpleNamespace(buffer=SimpleNamespace(write=closed, flush=closed))
    )
    assert remote.stream(["printf", "log\\nresult\\n"]) == (0, "log\nresult\n")


class TestConnectionFailure:
    def test_host_key_mismatch_exits_before_any_file_is_copied(self, home, fake_ssh):
        pinned_record(home)
        fake_ssh.codes["python3"] = remote.SSH_FAILED
        with pytest.raises(LimError, match="host key does not match"):
            remote.update_remote(make_options(), remote_mode("pi", "pi.lan", "op"))
        assert [command[0] for command in fake_ssh.commands()] == ["python3"]
        assert fake_ssh.uploads == []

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
