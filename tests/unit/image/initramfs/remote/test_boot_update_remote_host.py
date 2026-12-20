import io
import json
import tarfile

import pytest

from lim.core.errors import LimError
from lim.image.initramfs.update import register, remote
from lim.image.initramfs.update.options import CHECK_FAILED
from lim.image.security import hostkeys, unlock
from tests.unit.image.initramfs.boot_update_image import (
    KEPT_ONION,
    NEW_KEY,
    make_options,
)
from tests.unit.image.initramfs.remote.fakes import (
    INITRAMFS_KEY,
    NEW_SYSTEM_KEY,
    TEMP_DIR,
    pinned_record,
    remote_command,
    remote_mode,
    result_json,
)

MODE = remote_mode("pi", KEPT_ONION, "op")
OUTDATED_MARKER = register.check_marker(current=False)
CURRENT_MARKER = register.check_marker(current=True)


def _key(tmp_path, text):
    path = tmp_path / "unlock.pub"
    path.write_text(text)
    return path


@pytest.fixture
def remote_home(home):
    pinned_record(home)
    return home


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
        fake_ssh.run_result = (0, f"log\n{result_json('fresh' * 11 + 'a.onion')}\n")
        remote.update_remote(make_options(rotate_onion=True), MODE)
        record = json.loads((unlock.records_dir(remote_home) / "pi.json").read_text())
        assert record["target"] == "fresh" * 11 + "a.onion"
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

    def test_missing_result_line_is_an_error(self, fake_ssh):
        fake_ssh.run_result = (0, "[INFO]: done\n")
        with pytest.raises(LimError, match="no JSON result"):
            remote.update_remote(make_options(), MODE)

    def test_outdated_check_exits_non_zero_and_records_nothing(self, remote_home, fake_ssh):
        before = hostkeys.known_hosts_path(remote_home).read_text()
        fake_ssh.run_result = (
            remote.CHECK_OUTDATED,
            f"changed /etc/initramfs-tools/hooks/tor\r\n{OUTDATED_MARKER}\r\n",
        )
        with pytest.raises(SystemExit) as excinfo:
            remote.update_remote(make_options(check=True), MODE)
        assert excinfo.value.code == 1
        assert "--check" in fake_ssh.commands()[-1]
        assert hostkeys.known_hosts_path(remote_home).read_text() == before

    def test_current_check_with_its_marker_succeeds(self, fake_ssh, capsys):
        fake_ssh.run_result = (0, f"unchanged\n{CURRENT_MARKER}\n")
        remote.update_remote(make_options(check=True), MODE)
        assert "is current" in capsys.readouterr().out

    def test_a_failed_remote_check_is_an_error_not_outdated(self, fake_ssh):
        fake_ssh.run_result = (CHECK_FAILED, "[ERROR]: lsinitramfs is missing\n")
        with pytest.raises(LimError, match=r"boot file check on .* failed"):
            remote.update_remote(make_options(check=True), MODE)

    @pytest.mark.parametrize(
        ("code", "output"),
        [
            (remote.CHECK_OUTDATED, "sudo: 3 incorrect password attempts\n"),
            (remote.CHECK_OUTDATED, "Traceback (most recent call last):\nOSError: boom\n"),
            (remote.CHECK_OUTDATED, f"{OUTDATED_MARKER}\nTraceback\n"),
            (remote.CHECK_OUTDATED, f"{CURRENT_MARKER}\n"),
            (remote.CHECK_OUTDATED, ""),
            (0, "unchanged\n"),
            (0, f"{OUTDATED_MARKER}\n"),
        ],
    )
    def test_check_exit_without_its_completion_marker_is_a_failure(self, fake_ssh, code, output):
        fake_ssh.run_result = (code, output)
        with pytest.raises(LimError, match=r"boot file check on .* failed"):
            remote.update_remote(make_options(check=True), MODE)


FORGED_RESULTS = [
    {"onion": f'{KEPT_ONION}\nMatch exec "touch /tmp/owned"'},
    {"onion": "evil.example"},
    {"host_keys": [f"{INITRAMFS_KEY}\nHost *"]},
    {"system_host_keys": NEW_SYSTEM_KEY},
    {"unlock_command": ["cryptroot-unlock"]},
    {"unlock_command": "-oProxyCommand=touch /tmp/owned"},
]


@pytest.mark.parametrize("forged", FORGED_RESULTS)
def test_forged_result_is_refused_before_any_ssh_file_changes(remote_home, fake_ssh, forged):
    ssh_files = [hostkeys.known_hosts_path(remote_home), remote_home / hostkeys.SSH_CONFIG_SUBPATH]
    before = [path.read_text() if path.is_file() else "" for path in ssh_files]
    fake_ssh.run_result = (
        0,
        f"log\n{json.dumps({**json.loads(result_json(KEPT_ONION)), **forged})}\n",
    )
    with pytest.raises(LimError, match="boot update result"):
        remote.update_remote(make_options(), MODE)
    assert [path.read_text() if path.is_file() else "" for path in ssh_files] == before


@pytest.mark.usefixtures("remote_home")
@pytest.mark.parametrize(("answer", "reboots"), [("y", True), ("n", False), ("yes", False)])
def test_reboot_runs_only_on_answer_y(fake_ssh, answers, answer, reboots):
    answers(answer)
    remote.update_remote(make_options(), MODE)
    assert (["sudo", "reboot"] in fake_ssh.commands()) is reboots


@pytest.mark.usefixtures("remote_home")
def test_reboot_ending_in_an_ssh_failure_is_reported_unconfirmed(fake_ssh, answers, capsys):
    answers("y")
    fake_ssh.reboot_code = remote.SSH_FAILED
    remote.update_remote(make_options(), MODE)
    warnings = [line for line in capsys.readouterr().out.splitlines() if "[WARNING]" in line]
    assert any("reboot is unconfirmed" in line for line in warnings)
