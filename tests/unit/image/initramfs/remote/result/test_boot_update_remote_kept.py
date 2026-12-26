import argparse
import contextlib
import io
import json
import tarfile

import pytest

from lim.core import ui
from lim.core.errors import LimError
from lim.image.initramfs import keygen
from lim.image.initramfs.update import options, register, remote, remote_target, running
from lim.image.security import unlock
from tests.unit.image.initramfs.boot_update_image import (
    KEPT_ONION,
    make_options,
    new_key_file,
)
from tests.unit.image.initramfs.remote.fakes import (
    FULL_LISTING,
    LOCAL_MODE,
    read_record,
    rebuilds_images,
    remote_command,
    remote_mode,
    running_root,
)

MODE = remote_mode("pi", KEPT_ONION, "op")
ROTATE = {"rotate_host_keys": True}


class Target:
    def __init__(self, tmp_path, fake_ssh, fake_runner, monkeypatch):
        self.backend, self.root = running_root(tmp_path)
        self.folder = tmp_path / "sent"
        self.folder.mkdir()
        self.fake_ssh, self.fake_runner, self.monkeypatch = fake_ssh, fake_runner, monkeypatch
        self.disturbed = False
        self.output = ""
        rebuilds_images(monkeypatch)
        fake_runner.outputs["lsinitramfs"] = FULL_LISTING
        fake_runner.outputs["dropbearkey"] = "ssh-ed25519 AAAAdropbear root@pi\n"
        monkeypatch.setattr(running, "ROOT", self.root)
        monkeypatch.setattr(running, "BACKUP_PARENT", tmp_path / "backups")
        monkeypatch.setattr(remote.runner, "stream", self.stream)

    def _unpack(self, name, attribute):
        with tarfile.open(fileobj=io.BytesIO(self.fake_ssh.uploads[-1])) as archive:
            data = archive.extractfile(name).read()
        path = self.folder / name
        path.write_bytes(data)
        self.monkeypatch.setattr(register, attribute, path)

    def stream(self, argv, *, with_errors):
        assert not with_errors
        command = remote_command(argv)
        if command[:2] == ["sudo", "reboot"]:
            return 0, ""
        self._unpack(register.KEY_FILE.name, "KEY_FILE")
        self._unpack(register.REQUEST_FILE.name, "REQUEST_FILE")
        parser = argparse.ArgumentParser()
        options.add_arguments(parser)
        flags = command[command.index("--auto-confirm") + 1 :]
        printed = io.StringIO()
        code = 0
        with contextlib.redirect_stdout(printed):
            try:
                running.run_running_system(options.from_args(parser.parse_args(flags)), LOCAL_MODE)
            except SystemExit as exc:
                code = exc.code
        self.output = printed.getvalue()
        if self.disturbed:
            return code, self.output.replace("lim:", "lim:Broadcast message\r\n", 1)
        return code, self.output

    def rotations(self):
        return len(self.fake_runner.find("dropbearkey", "-t"))


@pytest.fixture
def target(remote_home, tmp_path, fake_ssh, fake_runner, monkeypatch):
    monkeypatch.setattr(ui, "confirm", lambda _question: False)
    machine = Target(tmp_path, fake_ssh, fake_runner, monkeypatch)
    machine.home = remote_home
    return machine


def _lose_the_result(target, **flags):
    target.disturbed = True
    with pytest.raises(LimError, match="no result arrived"):
        remote.update_remote(make_options(**flags), MODE)
    target.disturbed = False


def _pending(home):
    return list(unlock.records_dir(home).glob("*.pending"))


def test_the_next_run_saves_a_lost_result_without_a_second_change(target):
    _lose_the_result(target, **ROTATE)
    once = target.rotations()
    assert once
    assert "unlock_command" not in read_record(target.home)
    remote.update_remote(make_options(**ROTATE), MODE)
    assert target.rotations() == once
    assert read_record(target.home)["unlock_command"] == "cryptroot-unlock"
    assert "keeps those keys" in target.output
    assert _pending(target.home) == []


def test_after_a_saved_result_the_same_command_changes_again(target):
    remote.update_remote(make_options(**ROTATE), MODE)
    once = target.rotations()
    remote.update_remote(make_options(**ROTATE), MODE)
    assert target.rotations() == 2 * once


def test_a_plain_run_that_is_lost_too_keeps_the_lost_rotation_in_mind(target):
    _lose_the_result(target, **ROTATE)
    once = target.rotations()
    _lose_the_result(target)
    remote.update_remote(make_options(**ROTATE), MODE)
    assert target.rotations() == once


def test_a_plain_run_that_records_the_keys_ends_the_lost_rotation(target):
    _lose_the_result(target, **ROTATE)
    once = target.rotations()
    remote.update_remote(make_options(), MODE)
    assert _pending(target.home) == []
    remote.update_remote(make_options(**ROTATE), MODE)
    assert target.rotations() == 2 * once


def test_a_rotation_that_never_reaches_the_system_keeps_the_lost_one(target, fake_ssh):
    _lose_the_result(target, **ROTATE)
    once = target.rotations()
    fake_ssh.codes["python3"] = remote.SSH_FAILED
    with pytest.raises(LimError, match="SSH to"):
        remote.update_remote(make_options(rotate_onion=True), MODE)
    fake_ssh.codes.clear()
    remote.update_remote(make_options(**ROTATE), MODE)
    assert target.rotations() == once


def test_keys_recorded_from_the_plugged_in_disk_end_the_lost_rotation(target):
    _lose_the_result(target, **ROTATE)
    once = target.rotations()
    result = register.result_of(target.backend, target.root, KEPT_ONION)
    register.register(make_options(**ROTATE), ("pi", read_record(target.home)), result)
    remote.update_remote(make_options(**ROTATE), MODE)
    assert target.rotations() == 2 * once


def test_the_run_after_a_lost_onion_rotation_keeps_the_new_address(target, monkeypatch):
    addresses = iter(["a" * 56 + ".onion", "b" * 56 + ".onion"])

    def generate(root, _script, folder, **_options):
        staged = root / folder.lstrip("/")
        staged.mkdir(parents=True)
        (staged / "hostname").write_text(f"{next(addresses)}\n")

    monkeypatch.setattr(keygen, "chroot_script", generate)
    _lose_the_result(target, rotate_onion=True)
    remote.update_remote(make_options(rotate_onion=True), MODE)
    assert read_record(target.home)["target"] == "a" * 56 + ".onion"


def test_the_run_after_a_lost_system_key_rotation_restarts_sshd_no_more(target, fake_runner):
    fake_runner.success_by_fragment["systemctl cat -- ssh.service"] = True
    both = {**ROTATE, "rotate_system_host_keys": True}
    _lose_the_result(target, **both)
    remote.update_remote(make_options(**both), MODE)
    assert len(fake_runner.find("systemctl", "restart", "ssh.service")) == 1


def _rebuilds(target):
    return len(target.fake_runner.find("update-initramfs", "-u"))


def test_the_run_after_a_lost_result_still_checks_and_rebuilds(target):
    _lose_the_result(target, **ROTATE)
    once, built = target.rotations(), _rebuilds(target)
    hook = target.backend.tor_files(target.root)[0][1]
    hook.write_text("old hook\n")
    remote.update_remote(make_options(**ROTATE), MODE)
    assert target.rotations() == once
    assert _rebuilds(target) > built
    assert "changed  /etc/initramfs-tools/hooks/tor" in target.output


def test_keys_that_changed_since_the_lost_run_are_replaced_again(target):
    _lose_the_result(target, **ROTATE)
    once = target.rotations()
    key = target.root / "etc/ssh/ssh_host_ed25519_key.pub"
    key.write_text("ssh-ed25519 AAAAchanged root@pi\n")
    remote.update_remote(make_options(**ROTATE), MODE)
    assert target.rotations() == 2 * once
    assert "keys changed since" in target.output


@pytest.mark.parametrize(
    "damaged", [{}, {"result": {}}, {"result": {"onion": ""}}, {"result": "text"}]
)
def test_a_damaged_kept_result_does_not_stop_the_next_rotation(target, damaged):
    _lose_the_result(target, **ROTATE)
    once = target.rotations()
    kept = target.root / remote_target.KEPT_RESULT_PATH
    token = json.loads(kept.read_text())["request"]
    kept.write_text(json.dumps({"request": token, **damaged}))
    remote.update_remote(make_options(**ROTATE), MODE)
    assert target.rotations() == 2 * once


def test_a_kept_file_that_holds_a_list_does_not_stop_the_next_rotation(target):
    _lose_the_result(target, **ROTATE)
    once = target.rotations()
    (target.root / remote_target.KEPT_RESULT_PATH).write_text("[]")
    remote.update_remote(make_options(**ROTATE), MODE)
    assert target.rotations() == 2 * once


def test_a_result_that_cannot_be_kept_still_reaches_this_machine(target):
    (target.root / "var").mkdir(exist_ok=True)
    (target.root / "var/lib").write_text("no folder\n")
    remote.update_remote(make_options(**ROTATE), MODE)
    assert "Could not keep the result" in target.output
    assert read_record(target.home)["unlock_command"] == "cryptroot-unlock"


def test_the_kept_result_is_readable_by_root_only(target):
    remote.update_remote(make_options(**ROTATE), MODE)
    assert (target.root / remote_target.KEPT_RESULT_PATH).stat().st_mode & 0o777 == 0o600


def test_a_check_marks_nothing_as_pending(target):
    remote.update_remote(make_options(check=True, **ROTATE), MODE)
    assert _pending(target.home) == []
    assert not (target.root / remote_target.KEPT_RESULT_PATH).exists()


@pytest.mark.usefixtures("remote_home")
def test_a_new_authorized_key_under_the_same_name_is_a_new_request(tmp_path):
    key = new_key_file(tmp_path)
    asked = make_options(rotate_host_keys=True, authorized_keys=(key,))
    first = remote_target.request_token("pi", asked)
    assert remote_target.request_token("pi", asked) == first
    key.write_text("ssh-ed25519 AAAAother other@host\n")
    assert remote_target.request_token("pi", asked) != first
