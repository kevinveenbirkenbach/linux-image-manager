import hashlib
import io
import sys
from dataclasses import replace

import pytest

from lim import catalog, cli
from lim.cli import Command
from lim.core import system
from lim.core.errors import LimError
from lim.image.initramfs.update.options import BootUpdateOptions
from lim.image.security.tang.options import NO_TANG


@pytest.fixture(autouse=True)
def no_input(monkeypatch):
    monkeypatch.setattr(
        "builtins.input", lambda *args: (_ for _ in ()).throw(AssertionError("unexpected prompt"))
    )


def test_every_command_dispatches_to_its_function(monkeypatch):
    executed = []
    monkeypatch.setitem(
        cli.COMMANDS, "lock", Command(lambda: executed.append("lock"), "d", needs_root=False)
    )
    cli.main(["--type", "lock", "--auto-confirm"])
    assert executed == ["lock"]


def test_output_reaches_a_pipe_before_the_command_runs(monkeypatch):
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="utf-8"))
    written = []
    monkeypatch.setitem(
        cli.COMMANDS, "lock", Command(lambda: written.append(raw.getvalue()), "d", needs_root=False)
    )
    cli.main(["--type", "lock", "--auto-confirm"])
    assert b"Selected command: lock" in written[0]


def test_needs_root_command_requests_root(monkeypatch):
    escalated = []
    monkeypatch.setattr(system, "ensure_root", lambda: escalated.append(True))
    monkeypatch.setitem(cli.COMMANDS, "backup", Command(lambda: None, "d", needs_root=True))
    cli.main(["--type", "backup", "--auto-confirm"])
    assert escalated == [True]


def test_confirmation_prompt_waits_for_enter(monkeypatch):
    prompts = []
    executed = []
    monkeypatch.setattr("builtins.input", lambda *args: prompts.append(args) or "")
    monkeypatch.setitem(
        cli.COMMANDS, "lock", Command(lambda: executed.append(True), "d", needs_root=False)
    )
    cli.main(["--type", "lock"])
    assert len(prompts) == 1
    assert executed == [True]


def test_lim_error_exits_with_code_1(monkeypatch):
    def failing():
        raise LimError("boom")

    monkeypatch.setitem(cli.COMMANDS, "lock", Command(failing, "d", needs_root=False))
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--type", "lock", "--auto-confirm"])
    assert excinfo.value.code == 1


@pytest.fixture
def empty_catalog(monkeypatch, tmp_path):
    path = tmp_path / "catalog.yml"
    path.write_text("arch_rpi_images: {}\n")
    monkeypatch.setitem(catalog._SOURCE, "catalog", catalog._SOURCE["catalog"])
    return path


@pytest.fixture
def seen_catalogs(monkeypatch):
    seen = []
    monkeypatch.setitem(
        cli.COMMANDS,
        "lock",
        Command(lambda: seen.append(catalog.arch_rpi_images()), "d", needs_root=False),
    )
    return seen


def test_catalog_option_selects_the_pinned_alternative_catalog(empty_catalog, seen_catalogs):
    digest = hashlib.sha256(empty_catalog.read_bytes()).hexdigest()
    cli.main(
        [
            "--type",
            "lock",
            "--auto-confirm",
            "--catalog",
            str(empty_catalog),
            "--catalog-sha256",
            digest,
        ]
    )
    assert seen_catalogs == [{}]


@pytest.mark.parametrize("pin", [[], ["--catalog-sha256", "0" * 64]])
def test_unpinned_or_mismatching_catalog_exits_before_the_command(
    empty_catalog, seen_catalogs, pin
):
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--type", "lock", "--auto-confirm", "--catalog", str(empty_catalog), *pin])
    assert excinfo.value.code == 1
    assert seen_catalogs == []
    assert catalog.arch_rpi_images()


def test_catalog_pin_without_catalog_exits_before_the_command(seen_catalogs):
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--type", "lock", "--auto-confirm", "--catalog-sha256", "0" * 64])
    assert excinfo.value.code == 1
    assert seen_catalogs == []


def test_missing_catalog_exits_with_code_1(monkeypatch, tmp_path):
    monkeypatch.setitem(catalog._SOURCE, "catalog", catalog._SOURCE["catalog"])
    monkeypatch.setitem(cli.COMMANDS, "lock", Command(lambda: None, "d", needs_root=False))
    with pytest.raises(SystemExit) as excinfo:
        cli.main(
            [
                "--type",
                "lock",
                "--auto-confirm",
                "--catalog",
                str(tmp_path / "none.yml"),
                "--catalog-sha256",
                "0" * 64,
            ]
        )
    assert excinfo.value.code == 1


def test_unknown_type_is_rejected_by_argparse():
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--type", "does-not-exist"])
    assert excinfo.value.code == 2


def test_type_defaults_to_guided():
    assert cli.build_parser().parse_args([]).type == "guided"


def test_all_registered_commands_have_descriptions():
    for name, command in cli.COMMANDS.items():
        assert command.description, name
        assert callable(command.func), name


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
            ),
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
    assert seen[0][1] == replace(NO_TANG, remove=True)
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


def test_boot_update_flags_need_the_boot_update_type(monkeypatch):
    monkeypatch.setitem(cli.COMMANDS, "lock", Command(lambda: None, "d", needs_root=False))
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--type", "lock", "--auto-confirm", "--rotate-onion"])
    assert excinfo.value.code == 2
