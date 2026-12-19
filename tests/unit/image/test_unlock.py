import os
import pwd
import stat
import subprocess

import pytest

from lim import cli
from lim.core import statefile
from lim.core.errors import LimError
from lim.image.security import hostkeys, unlock
from tests.unit.image.initramfs.remote.fakes import effective_ssh_config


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
        config = effective_ssh_config(unlock.build_unlock_argv("a.onion", "", "", "boot.pi"))
        assert config["hostkeyalias"] == "boot.pi"
        assert config["userknownhostsfile"] == str(tmp_path / hostkeys.KNOWN_HOSTS_SUBPATH)
        assert config["globalknownhostsfile"] == "/dev/null"
        assert config["stricthostkeychecking"] == "true"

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


def test_records_whose_names_extend_each_other_keep_every_pin(tmp_path):
    owner = pwd.struct_passwd(("op", "x", os.getuid(), os.getgid(), "", str(tmp_path), "/bin/sh"))
    for name in ("pi", "pi-system"):
        record = {"target": f"{name}.lan", "key": "", "luks_uuid": name}
        keys = unlock.PinKeys([f"ssh-ed25519 BOOT{name}"], [f"ssh-ed25519 SYS{name}"])
        unlock.store_and_pin(owner, name, record, keys)
    lines = hostkeys.known_hosts_path(tmp_path).read_text().splitlines()
    assert sorted(lines) == sorted(
        [
            *(
                f"{hostkeys.host_key_alias(name)} ssh-ed25519 BOOT{name}"
                for name in ("pi", "pi-system")
            ),
            *(
                f"{hostkeys.system_host_key_alias(name)} ssh-ed25519 SYS{name}"
                for name in ("pi", "pi-system")
            ),
        ]
    )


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


class TestPinnedConfigBlock:
    def test_block_lets_only_the_lim_known_hosts_decide(self, tmp_path):
        config = tmp_path / "config"
        config.write_text(hostkeys.config_block("boot.pi", "x.onion", "", tmp_path / "kh"))
        printed = subprocess.run(
            ["ssh", "-G", "-F", str(config), "boot.pi"], capture_output=True, text=True, check=True
        ).stdout
        effective = dict(line.split(" ", 1) for line in printed.splitlines())
        assert effective["globalknownhostsfile"] == "/dev/null"
        assert effective["userknownhostsfile"] == str(tmp_path / "kh")
