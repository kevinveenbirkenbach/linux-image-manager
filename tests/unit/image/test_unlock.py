import errno
import os
import pwd
import re
import stat

import pytest

from lim.core import statefile
from lim.core.errors import LimError
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.initramfs.update import remote_target
from lim.image.initramfs.update.remote_target import Connection
from lim.image.security import hostkeys, remote_unlock, unlock


class TestRecords:
    def test_save_and_load_record_roundtrip(self, tmp_path, monkeypatch):
        record = {"target": "xyz.onion", "key": "/k/id", "unlock_command": "cryptroot-unlock"}
        unlock.save_record(tmp_path, os.getuid(), os.getgid(), "myhost", record)
        assert (tmp_path / unlock.RECORDS_SUBPATH / "myhost.json").is_file()
        monkeypatch.setenv("HOME", str(tmp_path))
        (tmp_path / unlock.RECORDS_SUBPATH / "broken.json").write_text("[1]")
        (tmp_path / unlock.RECORDS_SUBPATH / "number.json").write_text('{"target": 5}')
        (tmp_path / unlock.RECORDS_SUBPATH / "empty.json").write_text("{}")
        assert unlock.load_records() == [("myhost", record)]

    def test_a_folder_whose_owner_cannot_be_set_is_named(self, tmp_path, monkeypatch, capsys):
        folder = tmp_path / unlock.RECORDS_SUBPATH

        def refuses(path, _uid, _gid):
            if path == folder:
                raise PermissionError(errno.EPERM, "refused", str(path))

        monkeypatch.setattr(os, "chown", refuses)
        unlock.save_record(tmp_path, os.getuid(), os.getgid(), "myhost", {"target": "x.onion"})
        assert unlock.read_record(folder / "myhost.json") == {"target": "x.onion"}
        assert repr(str(folder)) in capsys.readouterr().out

    def test_a_record_name_at_the_file_name_limit_is_saved_and_a_longer_one_refused(self, tmp_path):
        name = "h" * 250
        assert unlock.record_name(name) == name
        unlock.save_record(tmp_path, os.getuid(), os.getgid(), name, {"target": "x.onion"})
        saved = tmp_path / unlock.RECORDS_SUBPATH / f"{name}.json"
        assert unlock.read_record(saved) == {"target": "x.onion"}
        assert [path.name for path in saved.parent.iterdir()] == [saved.name]
        with pytest.raises(LimError, match="no valid hostname") as refused:
            unlock.record_name("h" * 251)
        assert "at most 250 characters" in str(refused.value)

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

    def test_a_lock_file_whose_owner_cannot_be_set_is_closed(self, tmp_path, monkeypatch):
        opened = []
        fchown = os.fchown

        def refuse_the_lock(descriptor, uid, gid):
            if stat.S_ISDIR(os.fstat(descriptor).st_mode):
                fchown(descriptor, uid, gid)
                return
            opened.append(descriptor)
            raise PermissionError(errno.EPERM, "Operation not permitted")

        monkeypatch.setattr(statefile.os, "fchown", refuse_the_lock)
        with pytest.raises(PermissionError):
            statefile._opened(tmp_path / "update.lock", os.getuid(), os.getgid())
        assert len(opened) == 1
        with pytest.raises(OSError, match=os.strerror(errno.EBADF)) as excinfo:
            os.fstat(opened[0])
        assert excinfo.value.errno == errno.EBADF


@pytest.mark.parametrize("address", ["abc.onion", "ABC.ONION", "abc.Onion."])
def test_an_onion_address_goes_through_tor_however_it_is_written(tmp_path, address):
    connection = Connection("pi", address, "op", tmp_path / "known_hosts", [])
    update = remote_target.ssh_argv(connection, [], tty=False)
    unlocked = remote_unlock.build_unlock_argv(address, "", "", "boot.pi")
    assert [update[0], unlocked[0]] == ["torsocks", "torsocks"]
