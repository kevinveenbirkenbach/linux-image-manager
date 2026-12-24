import os
import pwd
import re
import stat

import pytest

from lim import cli
from lim.core import statefile
from lim.core.errors import LimError
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.security import hostkeys, unlock


class TestBuildUnlockArgv:
    def test_onion_wraps_torsocks_and_runs_cryptroot_unlock(self):
        argv = unlock.build_unlock_argv("abc.onion", "/k/id", "cryptroot-unlock", "boot.pi")
        assert argv[0] == "torsocks"
        assert "root@abc.onion" in argv
        assert argv[argv.index("-i") + 1] == "/k/id"
        assert argv[-1] == "cryptroot-unlock"
        assert "-t" in argv

    def test_direct_target_is_plain_ssh(self):
        argv = unlock.build_unlock_argv("192.168.1.5", "", "", "boot.192.168.1.5")
        assert "torsocks" not in argv
        assert argv[-1] == "root@192.168.1.5"
        assert "-t" not in argv
        assert "-i" not in argv

    def test_host_key_is_checked_against_the_pinned_alias_only(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        argv = unlock.build_unlock_argv("a.onion", "", "", "boot.pi")
        assert {
            "HostKeyAlias=boot.pi",
            f"UserKnownHostsFile={tmp_path / hostkeys.KNOWN_HOSTS_SUBPATH}",
            "GlobalKnownHostsFile=/dev/null",
            "StrictHostKeyChecking=yes",
        } <= set(argv[: argv.index("--")])

    def test_recorded_option_shaped_command_never_reaches_ssh_options(self):
        argv = unlock.build_unlock_argv("10.0.0.9", "", "-oProxyCommand=touch x", "boot.pi")
        assert argv[argv.index("--") + 1 :] == ["root@10.0.0.9", "-oProxyCommand=touch x"]


class TestRemoteUnlock:
    @pytest.fixture
    def pinned_pi(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        known_hosts = tmp_path / hostkeys.KNOWN_HOSTS_SUBPATH
        known_hosts.parent.mkdir(parents=True)
        known_hosts.write_text("boot.pi ecdsa-sha2-nistp256 AAAAE2VjZHNh\n")
        monkeypatch.setattr(unlock, "_load_records", lambda: [("pi", {"target": "x.onion"})])

    @pytest.mark.usefixtures("pinned_pi")
    def test_saved_device_reached_by_ip_keeps_its_pinned_key(self, answers, fake_runner):
        answers("1", "10.0.0.9")
        unlock.remote_unlock()
        ssh = fake_runner.find("ssh")[0]
        assert "HostKeyAlias=boot.pi" in ssh
        assert ssh[-1] == "root@10.0.0.9"

    @pytest.mark.usefixtures("pinned_pi")
    def test_manual_entry_without_a_pinned_key_never_trusts_on_first_use(
        self, answers, fake_runner
    ):
        answers("", "10.0.0.9", "", "N")
        with pytest.raises(LimError, match="No host key is pinned"):
            unlock.remote_unlock()
        assert not fake_runner.find("ssh")


class TestRecords:
    def test_save_and_load_record_roundtrip(self, tmp_path, monkeypatch):
        record = {"target": "xyz.onion", "key": "/k/id", "unlock_command": "cryptroot-unlock"}
        unlock.save_record(tmp_path, os.getuid(), os.getgid(), "myhost", record)
        assert (tmp_path / unlock.RECORDS_SUBPATH / "myhost.json").is_file()
        monkeypatch.setattr(
            unlock, "records_dir", lambda home=None: tmp_path / unlock.RECORDS_SUBPATH
        )
        assert unlock._load_records() == [("myhost", record)]

    def test_a_record_name_near_the_file_name_limit_is_saved(self, tmp_path):
        name = "h" * 245
        unlock.save_record(tmp_path, os.getuid(), os.getgid(), name, {"target": "x.onion"})
        saved = tmp_path / unlock.RECORDS_SUBPATH / f"{name}.json"
        assert unlock.read_record(saved) == {"target": "x.onion"}
        assert [path.name for path in saved.parent.iterdir()] == [saved.name]

    def test_the_record_and_then_its_directory_are_synced(self, tmp_path, monkeypatch):
        synced = []
        sync = os.fsync

        def recording_fsync(descriptor):
            synced.append(stat.S_ISDIR(os.fstat(descriptor).st_mode))
            sync(descriptor)

        monkeypatch.setattr(os, "fsync", recording_fsync)
        unlock.save_record(tmp_path, os.getuid(), os.getgid(), "myhost", {"target": "x.onion"})
        assert synced == [False, True]


def _owner(home):
    return pwd.struct_passwd(("op", "x", os.getuid(), os.getgid(), "", str(home), "/bin/sh"))


def _store_and_pin(home, name):
    record = {"target": f"{name}.lan", "key": "", "luks_uuid": name}
    keys = unlock.PinKeys([f"ssh-ed25519 BOOT{name}"], [f"ssh-ed25519 SYS{name}"])
    unlock.store_and_pin(_owner(home), name, record, keys)


def _pins(*names):
    return sorted(
        line
        for name in names
        for line in (
            f"{hostkeys.host_key_alias(name)} ssh-ed25519 BOOT{name}",
            f"{hostkeys.system_host_key_alias(name)} ssh-ed25519 SYS{name}",
        )
    )


def _pinned(home):
    return sorted(hostkeys.known_hosts_path(home).read_text().splitlines())


def test_records_whose_names_extend_each_other_keep_every_pin(tmp_path):
    for name in ("pi", "pi-system"):
        _store_and_pin(tmp_path, name)
    assert _pinned(tmp_path) == _pins("pi", "pi-system")


def _saved_by_an_older_lim(home, names):
    for name in names:
        unlock.save_record(home, os.getuid(), os.getgid(), name, {"luks_uuid": name})
        _store_and_pin(home, name)


@pytest.mark.parametrize(
    ("earlier", "retired", "trusted"),
    [
        (["PI"], True, ["pi"]),
        (["PI", "pi"], True, ["pi"]),
        (["PI", "pi"], False, ["PI", "pi"]),
    ],
)
def test_a_saved_record_ends_the_trust_in_a_retired_device_of_its_name(
    tmp_path, earlier, retired, trusted
):
    _saved_by_an_older_lim(tmp_path, earlier)
    if retired:
        (unlock.records_dir(tmp_path) / "PI.json").unlink()
    _store_and_pin(tmp_path, "pi")
    assert _pinned(tmp_path) == _pins(*trusted)


def test_an_update_never_saves_the_twin_that_another_run_was_faster_with(tmp_path):
    _store_and_pin(tmp_path, "PI")
    with pytest.raises(LimError, match="only in case"):
        _store_and_pin(tmp_path, "pi")
    assert _pinned(tmp_path) == _pins("PI")
    assert [path.stem for path in unlock.records_dir(tmp_path).iterdir()] == ["PI"]


@pytest.mark.parametrize(
    ("earlier", "targets"),
    [(["PI"], {"PI": "PI.lan"}), (["PI", "pi"], {"PI": "PI.lan", "pi": "new.lan"})],
)
def test_a_build_replaces_only_the_record_of_exactly_its_name(tmp_path, earlier, targets):
    _saved_by_an_older_lim(tmp_path, earlier)
    built = {"hostname": "pi", "target": "new.lan", "key": "", "luks_uuid": "new"}
    keys = unlock.PinKeys(["ssh-ed25519 BOOTpi"], [])
    saved = unlock.save_and_pin(_owner(tmp_path), built, keys, tmp_path, replace=True)
    assert saved is ("pi" in earlier)
    records = unlock.records_dir(tmp_path).iterdir()
    assert {path.stem: unlock.read_record(path)["target"] for path in records} == targets


@pytest.mark.parametrize(
    ("backend", "options"),
    [
        (InitramfsToolsBackend(), {"--rotate-host-keys"}),
        (MkinitcpioBackend(), {"--rotate-host-keys", "--rotate-system-host-keys"}),
    ],
)
def test_a_missing_host_key_names_every_option_the_image_needs(tmp_path, capsys, backend, options):
    record = {"luks_uuid": "pi", "unlock_command": backend.unlock_command()}
    unlock.store_and_pin(_owner(tmp_path), "pi", record, unlock.PinKeys([], ["ssh-ed25519 SYS"]))
    printed = capsys.readouterr().out
    assert set(re.findall(r"--rotate\S+", printed)) == options


class TestOwnerIdentity:
    def test_a_root_run_writes_as_the_owner_and_restores_root(self, tmp_path, monkeypatch):
        euid, calls = [0], []

        def seteuid(uid):
            calls.append(("euid", uid))
            euid[0] = uid

        def failing_save(*_args):
            calls.append(("save", euid[0]))
            raise RuntimeError

        fakes = {
            "geteuid": lambda: euid[0],
            "getegid": lambda: 0,
            "getgroups": lambda: [0],
            "getgrouplist": lambda _name, gid: [gid, 77],
            "fchown": lambda *_args: None,
            "setgroups": lambda ids: calls.append(("groups", ids)),
            "setegid": lambda gid: calls.append(("egid", gid)),
            "seteuid": seteuid,
        }
        for name, fake in fakes.items():
            monkeypatch.setattr(statefile.os, name, fake)
        monkeypatch.setattr(unlock, "save_record", failing_save)
        owner = pwd.struct_passwd(("op", "x", 4242, 4343, "", str(tmp_path), "/bin/sh"))
        with pytest.raises(RuntimeError):
            unlock.store_and_pin(owner, "pi", {"luks_uuid": "u"}, unlock.PinKeys([], []))
        assert calls == [
            ("groups", [4343, 77]),
            ("egid", 4343),
            ("euid", 4242),
            ("save", 4242),
            ("euid", 0),
            ("egid", 0),
            ("groups", [0]),
        ]


class TestCliRegistration:
    def test_remote_unlock_registered_without_root(self):
        command = cli.COMMANDS["remote-unlock"]
        assert command.func is unlock.remote_unlock
        assert command.needs_root is False
