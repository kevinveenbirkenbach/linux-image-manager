import io
import signal
import tarfile

import pytest

from lim.core.errors import LimError
from lim.image.initramfs.update import register, remote
from lim.image.security import hostkeys
from tests.unit.image.initramfs._boot_update_image import (
    KEPT_ONION,
    NEW_KEY,
    ended_by,
    make_options,
    signal_before,
)
from tests.unit.image.initramfs.remote._fakes import (
    ANSWER,
    FRESH_ONION,
    INITRAMFS_KEY,
    NEW_SYSTEM_KEY,
    TEMP_DIR,
    read_record,
    remote_command,
    remote_mode,
    result_data,
)

MODE = remote_mode("pi", KEPT_ONION, "op")


def _key(tmp_path, text):
    path = tmp_path / "unlock.pub"
    path.write_text(text)
    return path


@pytest.mark.usefixtures("remote_home")
class TestRemoteRun:
    def test_streams_the_package_and_runs_it_as_root_in_the_temp_dir(
        self, tmp_path, fake_ssh, answers
    ):
        answers("n")
        options = make_options(authorized_keys=(_key(tmp_path, f"{NEW_KEY}\n"),))
        remote.update_remote(options, MODE)
        assert fake_ssh.commands() == [
            ["python3", "-I", "-c", "'import yaml'"],
            ["mktemp", "-d"],
            ["tar", "-x", "-C", TEMP_DIR],
            ["rm", "-rf", "--", TEMP_DIR],
            [
                *("sudo", "python3", "-I", "-B", f"{TEMP_DIR}/main.py"),
                *("--type", "boot-update", "--running-system", "--auto-confirm"),
                *("--authorized-key", f"{TEMP_DIR}/keys/0.pub"),
            ],
        ]
        assert fake_ssh.captured[-1][0] == "torsocks"

    def test_upload_holds_lim_and_the_public_keys_only(self, tmp_path, fake_ssh, answers):
        answers("n")
        options = make_options(authorized_keys=(_key(tmp_path, f"{NEW_KEY}\n"),))
        remote.update_remote(options, MODE)
        (upload,) = fake_ssh.uploads
        with tarfile.open(fileobj=io.BytesIO(upload)) as archive:
            names = archive.getnames()
            key = archive.extractfile("keys/0.pub").read().decode()
        assert {"main.py", "lim/cli.py", "keys/0.pub"} <= set(names)
        assert [name for name in names if "__pycache__" in name] == []
        assert key == f"{NEW_KEY}\n"

    def test_private_key_is_refused_before_connecting(self, tmp_path, fake_ssh):
        options = make_options(authorized_keys=(_key(tmp_path, "-----BEGIN PRIVATE KEY-----\n"),))
        with pytest.raises(LimError, match="private key"):
            remote.update_remote(options, MODE)
        assert fake_ssh.commands() == []

    def test_result_is_recorded_and_pinned_like_the_offline_run(
        self, remote_home, fake_ssh, answers
    ):
        answers("n")
        fake_ssh.answer = result_data(FRESH_ONION)
        remote.update_remote(make_options(rotate_onion=True), MODE)
        record = read_record(remote_home)
        assert record["target"] == FRESH_ONION
        assert record["luks_uuid"] == "disk-a"
        pinned = hostkeys.known_hosts_path(remote_home).read_text().splitlines()
        assert f"{hostkeys.host_key_alias('pi')} {INITRAMFS_KEY}" in pinned
        system_key = " ".join(NEW_SYSTEM_KEY.split()[:2])
        assert f"{hostkeys.system_host_key_alias('pi')} {system_key}" in pinned

    def test_temp_dir_is_removed_after_the_new_system_key_is_pinned(
        self, remote_home, fake_ssh, answers, monkeypatch
    ):
        answers("n")
        known_hosts = hostkeys.known_hosts_path(remote_home)
        pins_seen = []

        def capturing(argv, data):
            pins_seen.append(known_hosts.read_text())
            return fake_ssh.capture(argv, data)

        monkeypatch.setattr(remote, "capture", capturing)
        remote.update_remote(make_options(), MODE)
        assert remote_command(fake_ssh.captured[-1]) == ["rm", "-rf", "--", TEMP_DIR]
        assert " ".join(NEW_SYSTEM_KEY.split()[:2]) in pins_seen[-1]

    @pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGHUP, signal.SIGTERM])
    def test_a_stop_between_the_result_and_its_record_waits_for_the_record(
        self, remote_home, fake_ssh, monkeypatch, number
    ):
        fake_ssh.answer = result_data(FRESH_ONION)
        signal_before(monkeypatch, register, "register", number)
        ended = ended_by(lambda: remote.update_remote(make_options(rotate_onion=True), MODE))
        assert ended is KeyboardInterrupt
        assert read_record(remote_home)["target"] == FRESH_ONION
        assert remote_command(fake_ssh.captured[-1]) == ["rm", "-rf", "--", TEMP_DIR]
        assert ["sudo", "reboot"] not in fake_ssh.commands()

    @pytest.mark.parametrize("code", [remote.SSH_FAILED, 1])
    def test_a_reported_update_is_saved_even_when_ssh_fails_after_it(
        self, remote_home, fake_ssh, code
    ):
        fake_ssh.answer = result_data(FRESH_ONION)
        fake_ssh.run_result = (code, ANSWER)
        with pytest.raises(LimError, match="complete, and its unlock address and keys are saved"):
            remote.update_remote(make_options(rotate_onion=True), MODE)
        assert read_record(remote_home)["target"] == FRESH_ONION
        assert ["sudo", "reboot"] not in fake_ssh.commands()

    def test_unrecorded_result_removes_the_temp_dir_and_offers_no_reboot(
        self, fake_ssh, monkeypatch
    ):
        monkeypatch.setattr(register, "register", lambda *_args: False)
        with pytest.raises(LimError, match="not offering a reboot"):
            remote.update_remote(make_options(), MODE)
        assert remote_command(fake_ssh.captured[-1]) == ["rm", "-rf", "--", TEMP_DIR]
        assert ["sudo", "reboot"] not in fake_ssh.commands()

    def test_failed_target_run_removes_the_temp_dir_and_offers_no_reboot(self, fake_ssh):
        fake_ssh.run_result = (1, "lock-out check failed\n")
        with pytest.raises(LimError, match="No reboot is offered"):
            remote.update_remote(make_options(), MODE)
        assert fake_ssh.commands()[3] == ["rm", "-rf", "--", TEMP_DIR]
        assert ["sudo", "reboot"] not in fake_ssh.commands()


@pytest.mark.usefixtures("remote_home")
@pytest.mark.parametrize(("answer", "reboots"), [("y", True), ("n", False), ("yes", True)])
def test_reboot_runs_only_on_a_yes(fake_ssh, answers, answer, reboots):
    answers(answer)
    remote.update_remote(make_options(), MODE)
    assert (["sudo", "reboot"] in fake_ssh.commands()) is reboots


@pytest.mark.usefixtures("remote_home")
def test_a_script_without_an_answer_for_the_reboot_ends_well(fake_ssh, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    remote.update_remote(make_options(), MODE)
    assert ["sudo", "reboot"] not in fake_ssh.commands()
    assert "Not rebooting" in capsys.readouterr().out


@pytest.mark.usefixtures("remote_home")
def test_reboot_ending_in_an_ssh_failure_is_reported_unconfirmed(fake_ssh, answers, capsys):
    answers("y")
    fake_ssh.reboot_code = remote.SSH_FAILED
    remote.update_remote(make_options(), MODE)
    warnings = [line for line in capsys.readouterr().out.splitlines() if "[WARNING]" in line]
    assert any("reboot is unconfirmed" in line for line in warnings)
