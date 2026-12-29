from dataclasses import replace

import pytest

from lim import cli
from lim.cli import Command
from lim.image.initramfs.update.options import BootUpdateMode, BootUpdateOptions
from lim.image.security.tang.options import NO_TANG


def _recording(monkeypatch, name):
    seen = []
    command = Command(lambda *arguments: seen.append(arguments), "d", needs_root=False)
    monkeypatch.setitem(cli.COMMANDS, name, command)
    return seen


def test_boot_update_receives_its_options(monkeypatch, tmp_path):
    seen = _recording(monkeypatch, "boot-update")
    key = tmp_path / "k.pub"
    cli.main(["--type", "boot-update", "--auto-confirm", "--check", "--authorized-key", str(key)])
    assert seen == [
        (
            BootUpdateOptions(
                check=True,
                add_tor_unlock=False,
                authorized_keys=(key,),
                replace_authorized_keys=False,
                rotate_onion=False,
                rotate_host_keys=False,
                rotate_system_host_keys=False,
                unlock_target=None,
                accept_boot_files=(),
                auto_confirm=True,
            ),
            BootUpdateMode(remote=None, address=None, remote_user=None, running_system=False),
            NO_TANG,
        )
    ]


def test_boot_update_passes_the_cutover_and_target_flags(monkeypatch):
    seen = _recording(monkeypatch, "boot-update")
    argv = ["--rotate-host-keys", "--rotate-system-host-keys", "--unlock-target", "pi"]
    cli.main(["--type", "boot-update", "--auto-confirm", *argv])
    assert (seen[0][0].rotate_system_host_keys, seen[0][0].unlock_target) == (True, "pi")


def test_boot_update_and_image_receive_the_tang_options(monkeypatch):
    seen = _recording(monkeypatch, "boot-update")
    cli.main(["--type", "boot-update", "--auto-confirm", "--remove-tang-unlock"])
    assert seen[0][2] == replace(NO_TANG, remove=True)
    seen = _recording(monkeypatch, "image")
    cli.main(["--type", "image", "--auto-confirm"])
    assert seen == [(NO_TANG,)]


def test_accept_boot_file_is_repeatable(monkeypatch):
    seen = _recording(monkeypatch, "boot-update")
    argv = ["--accept-boot-file", "/boot/config.txt", "--accept-boot-file", "/boot/cmdline.txt"]
    cli.main(["--type", "boot-update", "--auto-confirm", *argv])
    assert [str(path) for path in seen[0][0].accept_boot_files] == [argv[1], argv[3]]


@pytest.mark.parametrize("name", sorted(set(cli.COMMANDS) - {"boot-update"}))
def test_accept_boot_file_is_refused_by_every_other_type(monkeypatch, name):
    argv = ["--auto-confirm", "--accept-boot-file", "/boot/config.txt"]
    accepted = _recording(monkeypatch, "boot-update")
    cli.main(["--type", "boot-update", *argv])
    seen = _recording(monkeypatch, name)
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--type", name, *argv])
    assert (len(accepted), excinfo.value.code, seen) == (1, 2, [])


@pytest.mark.parametrize("name", ["", "pi"])
def test_no_other_command_takes_an_unlock_target(monkeypatch, capsys, name):
    seen = _recording(monkeypatch, "lock")
    with pytest.raises(SystemExit):
        cli.main(["--type", "lock", "--auto-confirm", "--unlock-target", name])
    assert seen == []
    assert "need --type boot-update" in capsys.readouterr().err
