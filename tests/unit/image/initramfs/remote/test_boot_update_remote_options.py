from dataclasses import replace

import pytest

from lim import cli
from lim.core.errors import LimError
from lim.image.initramfs.update import entry, running
from lim.image.initramfs.update.options import BootUpdateMode
from lim.image.security.tang.options import NO_TANG
from tests.unit.image.initramfs._boot_update_image import make_options
from tests.unit.image.initramfs.remote._fakes import (
    TEMP_DIR,
    pinned_record,
    saved_record,
)


def _lim(argv):
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--type", "boot-update", "--auto-confirm", *argv])
    return excinfo.value.code


@pytest.fixture
def no_root(monkeypatch):
    monkeypatch.setattr(cli.system, "ensure_root", lambda: pytest.fail("remote run asked for root"))


@pytest.mark.usefixtures("no_root")
class TestRemoteOptions:
    def test_unknown_name_exits_listing_the_saved_names(self, home, fake_ssh, capsys):
        saved_record(home, "pi", {"target": "a.onion"})
        saved_record(home, "nas", {"target": "b.onion"})
        code = _lim(["--remote", "nope", "--address", "pi.lan", "--remote-user", "op"])
        assert code == 1
        error = capsys.readouterr().out
        assert "'nope'" in error
        assert "['nas', 'pi']" in error
        assert fake_ssh.commands() == []

    @pytest.mark.parametrize(
        "case",
        [
            (["--remote", "pi", "--remote-user", "op"], "needs --address"),
            (["--remote", "pi", "--address", "pi.lan"], "needs --remote-user"),
            (["--address", "pi.lan", "--remote-user", "op"], "need --remote NAME"),
        ],
    )
    def test_missing_flag_exits_naming_it(self, home, fake_ssh, capsys, case):
        argv, named = case
        pinned_record(home)
        assert _lim(argv) == 1
        assert named in capsys.readouterr().out
        assert fake_ssh.commands() == []

    @pytest.mark.parametrize(
        "argv",
        [
            ["--address=-oProxyCommand=x", "--remote-user", "op"],
            ["--address", "pi.lan", "--remote-user=-lroot"],
        ],
    )
    def test_option_shaped_address_or_user_is_refused(self, home, fake_ssh, argv):
        pinned_record(home)
        assert _lim(["--remote", "pi", *argv]) == 1
        assert fake_ssh.commands() == []

    def test_path_like_name_is_refused(self, home, fake_ssh):
        pinned_record(home)
        assert _lim(["--remote", "../pi", "--address", "pi.lan", "--remote-user", "op"]) == 1
        assert fake_ssh.commands() == []

    def test_unlock_target_is_refused_with_remote(self, home, fake_ssh, capsys):
        pinned_record(home)
        argv = ["--remote", "pi", "--address", "pi.lan", "--remote-user", "op"]
        assert _lim([*argv, "--add-tor-unlock", "--unlock-target", "pi"]) == 1
        assert "--unlock-target" in capsys.readouterr().out
        assert fake_ssh.commands() == []

    @pytest.mark.parametrize(
        "offline_only",
        [
            ["--accept-boot-file", "/boot/config.txt"],
            ["--remove-tang-unlock"],
        ],
    )
    def test_offline_only_flags_are_refused_with_remote(self, home, fake_ssh, offline_only):
        pinned_record(home)
        argv = ["--remote", "pi", "--address", "pi.lan", "--remote-user", "op"]
        assert _lim([*argv, "--add-tor-unlock", *offline_only]) == 1
        assert fake_ssh.commands() == []


@pytest.mark.parametrize(
    "wanted",
    [
        ("add_tor_unlock",),
        ("rotate_onion",),
        ("rotate_host_keys",),
        ("rotate_host_keys", "rotate_system_host_keys"),
    ],
)
def test_a_flag_asks_the_target_for_that_change_alone(home, fake_ssh, answers, monkeypatch, wanted):
    pinned_record(home)
    answers("n")
    remote = ["--remote", "pi", "--address", "pi.lan", "--remote-user", "op"]
    flags = [f"--{option.replace('_', '-')}" for option in wanted]
    cli.main(["--type", "boot-update", "--auto-confirm", *remote, *flags])
    (target,) = [argv for argv in fake_ssh.commands() if f"{TEMP_DIR}/main.py" in argv]
    asked = []
    monkeypatch.setattr(cli.system, "ensure_root", lambda: None)
    monkeypatch.setattr(running, "run_running_system", lambda options, _mode: asked.append(options))
    cli.main(target[target.index(f"{TEMP_DIR}/main.py") + 1 :])
    assert asked == [make_options(auto_confirm=True, **dict.fromkeys(wanted, True))]


def test_a_tang_binding_is_refused_with_remote():
    mode = BootUpdateMode(remote="pi", address="pi.lan", remote_user="op", running_system=False)
    tang = replace(NO_TANG, url="http://10.20.0.200", transport="wireguard")
    with pytest.raises(LimError, match="need the offline boot-update"):
        entry.boot_update(make_options(), mode, tang)


@pytest.mark.parametrize(
    "given",
    [("--remote", "pi"), ("--address", ""), ("--remote-user", ""), ("--running-system",)],
)
def test_remote_flags_need_the_boot_update_type(monkeypatch, given):
    monkeypatch.setitem(cli.COMMANDS, "lock", cli.Command(lambda: None, "d", needs_root=False))
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--type", "lock", "--auto-confirm", *given])
    assert excinfo.value.code == 2


@pytest.mark.usefixtures("no_root")
@pytest.mark.parametrize("name", ["boot-update", "image"])
def test_an_empty_record_name_is_refused_before_any_question(answers, capsys, name):
    answers()
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--type", name, "--remote", ""])
    shown = capsys.readouterr()
    assert (excinfo.value.code, shown.out) == (2, "")
    assert shown.err.splitlines()[1:] == [
        "lim: error: argument --remote: the name is empty; name a saved unlock record."
    ]
