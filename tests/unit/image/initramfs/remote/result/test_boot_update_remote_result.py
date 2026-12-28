import json

import pytest

from lim.core.errors import LimError
from lim.image.initramfs.update import register, remote
from lim.image.initramfs.update.options import CHECK_FAILED
from lim.image.security import hostkeys
from tests.unit.image.initramfs._boot_update_image import KEPT_ONION, make_options
from tests.unit.image.initramfs.remote._fakes import (
    ANSWER,
    FRESH_ONION,
    INITRAMFS_KEY,
    NEW_SYSTEM_KEY,
    printed_answer,
    read_record,
    remote_mode,
    result_data,
    saved_record,
)

MODE = remote_mode("pi", KEPT_ONION, "op")
KEY = "answer key of this run"
NEWER_KEY = "ssh-ed25519 AAAAnewer"
FRESH = result_data(FRESH_ONION)
EVIL = result_data("evil" * 14 + ".onion")
FOREIGN = printed_answer("key of somebody else", EVIL)
CLOSING_TEXT = f'", {json.dumps(EVIL)[1:]}'
OUTDATED = register.check_state(current=False)
CURRENT = register.check_state(current=True)
FORGED_RESULTS = [
    {"onion": f'{KEPT_ONION}\nMatch exec "touch /tmp/owned"'},
    {"onion": "evil.example"},
    {"host_keys": [f"{INITRAMFS_KEY}\nHost *"]},
    {"system_host_keys": NEW_SYSTEM_KEY},
    {"unlock_command": ["cryptroot-unlock"]},
    {"unlock_command": "-oProxyCommand=touch /tmp/owned"},
]


def _ssh_files(home):
    paths = [hostkeys.known_hosts_path(home), home / hostkeys.SSH_CONFIG_SUBPATH]
    return [path.read_text() if path.is_file() else "" for path in paths]


@pytest.mark.parametrize("foreign", [CLOSING_TEXT, FOREIGN, json.dumps(EVIL), "^C", "lim:"])
def test_foreign_text_at_any_place_never_changes_the_answer(foreign):
    printed = printed_answer(KEY, FRESH)
    places = range(len(printed) + 1)
    read = [
        register.answered(f"{printed[:place]}{foreign}{printed[place:]}", KEY) for place in places
    ]
    assert read[0] == read[-1] == FRESH
    assert [data for data in read if data not in (None, FRESH)] == []


def test_a_flood_of_false_marks_ends_without_an_answer():
    false_mark = f"lim:{'0' * 64}:9:"
    printed = printed_answer(KEY, FRESH)
    assert register.answered(f"{false_mark * 10}{printed}", KEY) == FRESH
    assert register.answered(f"{false_mark * register.MAX_MARKS}{printed}", KEY) is None


class TestUpdate:
    @pytest.mark.parametrize(
        "output",
        [f"log\r\n^C{ANSWER}\r\n^C", f"{ANSWER}\r\n{FOREIGN}\r\n", f"{FOREIGN}\r\n{ANSWER}\r\n"],
        ids=["ctrl-c", "foreign last", "foreign first"],
    )
    def test_only_the_sealed_answer_is_the_result(self, remote_home, fake_ssh, answers, output):
        answers("n")
        fake_ssh.answer = FRESH
        fake_ssh.run_result = (0, output)
        remote.update_remote(make_options(rotate_onion=True), MODE)
        assert read_record(remote_home)["target"] == FRESH_ONION

    @pytest.mark.parametrize("code", [0, 1, remote.SSH_FAILED])
    @pytest.mark.parametrize("output", ["[INFO]: done\n", f"log\r\n{FOREIGN}\r\n"])
    def test_without_a_sealed_answer_nothing_changes_here(
        self, remote_home, fake_ssh, code, output
    ):
        before = _ssh_files(remote_home)
        fake_ssh.run_result = (code, output)
        with pytest.raises(LimError):
            remote.update_remote(make_options(), MODE)
        assert read_record(remote_home)["target"] == KEPT_ONION
        assert _ssh_files(remote_home) == before

    @pytest.mark.usefixtures("remote_home")
    def test_a_finished_update_without_a_sealed_answer_names_the_way_out(self, fake_ssh):
        fake_ssh.run_result = (0, f"{FOREIGN}\r\n")
        with pytest.raises(LimError, match="Run the same command again before that system reboots"):
            remote.update_remote(make_options(), MODE)

    @pytest.mark.parametrize("newer", ["target", "pins"])
    def test_an_older_answer_never_replaces_what_another_run_saved(
        self, remote_home, fake_ssh, monkeypatch, newer
    ):
        def overtaken(argv, **options):
            if newer == "target":
                saved_record(remote_home, "pi", {**read_record(remote_home), "target": FRESH_ONION})
            else:
                with hostkeys.known_hosts_path(remote_home).open("a") as known_hosts:
                    known_hosts.write(f"{hostkeys.host_key_alias('pi')} {NEWER_KEY}\n")
            saved.append((read_record(remote_home), _ssh_files(remote_home)))
            return fake_ssh.stream(argv, **options)

        saved = []
        monkeypatch.setattr(remote.runner, "stream", overtaken)
        with pytest.raises(LimError, match=r"another run changed them.*without --remote"):
            remote.update_remote(make_options(rotate_host_keys=True), MODE)
        assert saved == [(read_record(remote_home), _ssh_files(remote_home))]

    @pytest.mark.parametrize("forged", FORGED_RESULTS)
    def test_forged_result_is_refused_before_any_ssh_file_changes(
        self, remote_home, fake_ssh, forged
    ):
        before = _ssh_files(remote_home)
        fake_ssh.answer = {**result_data(KEPT_ONION), **forged}
        with pytest.raises(LimError, match="boot update result"):
            remote.update_remote(make_options(), MODE)
        assert _ssh_files(remote_home) == before

    @pytest.mark.usefixtures("remote_home")
    def test_every_run_sends_a_new_key_and_never_on_the_command_line(self, fake_ssh, answers):
        answers("n", "n")
        keys = []
        for _ in range(2):
            remote.update_remote(make_options(), MODE)
            keys.append(fake_ssh.sent_key())
        assert len(set(keys)) == len(keys)
        words = [word for command in fake_ssh.commands() for word in command]
        assert [word for word in words if any(key in word for key in keys)] == []


class TestCheck:
    def test_outdated_check_exits_non_zero_and_records_nothing(self, remote_home, fake_ssh, capsys):
        before = _ssh_files(remote_home)
        output = f"changed /etc/initramfs-tools/hooks/tor\r\n{ANSWER}\r\n"
        fake_ssh.answer = OUTDATED
        fake_ssh.run_result = (remote.CHECK_OUTDATED, output)
        with pytest.raises(SystemExit) as excinfo:
            remote.update_remote(make_options(check=True), MODE)
        assert excinfo.value.code == 1
        assert "pi needs" in capsys.readouterr().out
        assert "--check" in fake_ssh.commands()[-1]
        assert _ssh_files(remote_home) == before

    @pytest.mark.usefixtures("remote_home")
    def test_current_check_with_its_marker_succeeds(self, fake_ssh, capsys):
        fake_ssh.answer = CURRENT
        remote.update_remote(make_options(check=True), MODE)
        assert "is current" in capsys.readouterr().out

    @pytest.mark.usefixtures("remote_home")
    @pytest.mark.parametrize(
        ("code", "output", "answer"),
        [
            (CHECK_FAILED, "[ERROR]: lsinitramfs is missing\n", CURRENT),
            (remote.CHECK_OUTDATED, "sudo: 3 incorrect password attempts\n", CURRENT),
            (remote.CHECK_OUTDATED, "Traceback (most recent call last):\nOSError\n", CURRENT),
            (remote.CHECK_OUTDATED, f"{ANSWER}\n", CURRENT),
            (remote.CHECK_OUTDATED, f"{json.dumps(OUTDATED)}\n", OUTDATED),
            (remote.CHECK_OUTDATED, "", OUTDATED),
            (0, "unchanged\n", CURRENT),
            (0, f"{json.dumps(CURRENT)}\n", CURRENT),
            (0, f"{ANSWER}\n", OUTDATED),
            (0, f"{ANSWER}\n", FRESH),
        ],
    )
    def test_check_without_its_matching_marker_is_a_failure(self, fake_ssh, code, output, answer):
        fake_ssh.answer = answer
        fake_ssh.run_result = (code, output)
        with pytest.raises(LimError, match=r"boot file check on .* failed"):
            remote.update_remote(make_options(check=True), MODE)
