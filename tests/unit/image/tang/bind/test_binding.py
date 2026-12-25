from pathlib import Path

import pytest

from lim.core import runner
from lim.core.errors import LimError
from lim.image.security.tang import binding
from tests.unit.image.tang.conftest import ADV

RELAY = "http://192.168.7.9:7500"
DIRECT = "http://10.8.0.1:7500"
DEVICE = "/dev/sda2"
ROOT = Path("/mnt/root")
OLD_ADV = {"keys": [{"kty": "EC", "alg": "ES512", "x": "old"}]}
WANTED = binding.BindRequest(ADV, RELAY, DIRECT)


def _bind():
    staged = []
    slot = binding.add(ROOT, DEVICE, WANTED, staged)
    for pending in staged:
        pending.commit()
    return slot


def _pending():
    staged = []
    binding.add(ROOT, DEVICE, WANTED, staged)
    (pending,) = staged
    return pending


def _unbound(luks):
    return [int(cmd[cmd.index("-s") + 1]) for cmd in luks.commands if "unbind" in cmd]


class TestTwoPhase:
    def test_add_keeps_the_old_slot_until_the_commit(self, luks):
        luks.add(1, (RELAY, DIRECT), OLD_ADV)
        pending = _pending()
        assert sorted(luks.slots) == [0, 1, 2]
        pending.commit()
        assert sorted(luks.slots) == [0, 2]
        assert _unbound(luks) == [1]

    def test_abort_removes_only_the_new_slot(self, luks):
        luks.add(1, (RELAY, DIRECT), OLD_ADV)
        _pending().abort()
        assert sorted(luks.slots) == [0, 1]
        assert _unbound(luks) == [2]

    def test_duplicates_go_on_the_commit_and_stay_on_an_abort(self, luks):
        luks.add(1, (RELAY, DIRECT), OLD_ADV)
        luks.add(2, (RELAY, DIRECT), ADV)
        _pending().abort()
        assert sorted(luks.slots) == [0, 1, 2]
        _pending().commit()
        assert sorted(luks.slots) == [0, 2]


class TestBind:
    def test_fresh_bind_takes_a_new_slot_and_keeps_the_passphrase_slot(self, luks):
        assert _bind() == 1
        assert luks.slots[0] is None
        assert luks.actions() == ["bind", "list"]
        assert all(cmd[:2] == ["chroot", str(ROOT)] for cmd in luks.commands if "luks" in cmd)

    def test_replacement_binds_and_lists_before_it_unbinds_the_old_slot(self, luks):
        luks.add(1, (RELAY, DIRECT), OLD_ADV)
        assert _bind() == 2
        assert luks.actions() == ["bind", "list", "unbind"]
        assert sorted(luks.slots) == [0, 2]

    def test_failed_bind_keeps_the_old_binding(self, luks):
        luks.add(1, (RELAY, DIRECT), OLD_ADV)
        luks.failing.add("bind")
        with pytest.raises(LimError, match="old binding stays"):
            _bind()
        assert sorted(luks.slots) == [0, 1]
        assert "unbind" not in luks.actions()

    def test_new_slot_failing_the_list_check_is_removed_and_the_old_binding_stays(self, luks):
        luks.add(1, (RELAY, DIRECT), OLD_ADV)
        luks.listed_pin = "tang"
        with pytest.raises(LimError, match="clevis luks list"):
            _bind()
        assert sorted(luks.slots) == [0, 1]
        assert _unbound(luks) == [2]

    def test_a_failed_removal_of_the_unchecked_slot_names_that_slot(self, luks):
        luks.listed_pin = "tang"
        luks.failing.add("unbind")
        with pytest.raises(LimError, match=r"clevis luks list.*keyslot\(s\) 1 .*failed too"):
            _bind()

    def test_an_unreadable_header_after_the_bind_names_the_keyslot_left_behind(
        self, luks, monkeypatch
    ):
        read = runner.output

        def output(cmd, **options):
            if "bind" in luks.actions():
                raise LimError("cryptsetup luksDump failed.")
            return read(cmd, **options)

        monkeypatch.setattr(runner, "output", output)
        with pytest.raises(LimError, match=r"luksDump failed.*clevis luks unbind -d /dev/sda2"):
            _bind()
        assert sorted(luks.slots) == [0, 1]

    def test_a_binding_that_already_carries_the_advertisement_stays(self, luks):
        luks.add(1, (RELAY, DIRECT), ADV)
        assert _bind() == 1
        assert luks.actions() == []

    def test_a_keyslot_of_another_server_stays_and_is_named(self, luks, capsys):
        luks.add(1, ("http://192.168.7.8:7500", "http://10.8.0.9:7500"), OLD_ADV)
        assert _bind() == 2
        assert sorted(luks.slots) == [0, 1, 2]
        assert f"keyslot(s) 1 of {DEVICE}" in capsys.readouterr().out

    def test_the_keyslot_that_is_replaced_is_no_other_server(self, luks, capsys):
        luks.add(1, (RELAY, DIRECT), OLD_ADV)
        assert _bind() == 2
        assert f"keyslot(s) 1 of {DEVICE}" not in capsys.readouterr().out


class TestDuplicates:
    def test_the_duplicate_without_the_advertisement_is_removed(self, luks):
        luks.add(1, (RELAY, DIRECT), OLD_ADV)
        luks.add(2, (RELAY, DIRECT), ADV)
        assert _bind() == 2
        assert luks.actions() == ["unbind"]
        assert sorted(luks.slots) == [0, 2]

    def test_two_carrying_slots_keep_the_lower_one(self, luks):
        luks.add(1, (RELAY, DIRECT), ADV)
        luks.add(3, (RELAY, DIRECT), ADV)
        assert _bind() == 1
        assert sorted(luks.slots) == [0, 1]

    def test_neither_carrying_is_refused_before_any_write(self, luks):
        luks.add(1, (RELAY, DIRECT), OLD_ADV)
        luks.add(2, (RELAY, DIRECT), OLD_ADV)
        with pytest.raises(LimError, match="keyslots 1, 2"):
            binding.preflight(DEVICE, WANTED)
        with pytest.raises(LimError, match="keyslots 1, 2"):
            _bind()
        assert luks.actions() == []

    def test_a_run_without_an_advertisement_only_warns(self, luks, capsys):
        luks.add(1, (RELAY, DIRECT), OLD_ADV)
        luks.add(2, (RELAY, DIRECT), ADV)
        assert binding.report_duplicates(DEVICE) is True
        assert "keyslots 1, 2" in capsys.readouterr().out
        assert luks.actions() == []
        assert sorted(luks.slots) == [0, 1, 2]


class TestRemove:
    def test_every_tang_slot_goes_and_the_passphrase_slot_stays(self, luks):
        luks.add(1, (RELAY, DIRECT), OLD_ADV)
        luks.add(2, (RELAY, DIRECT), ADV)
        pending = binding.removal(ROOT, DEVICE)
        pending.abort()
        assert luks.actions() == []
        pending.commit()
        assert luks.slots == {0: None}
        assert luks.actions() == ["unbind", "unbind"]
