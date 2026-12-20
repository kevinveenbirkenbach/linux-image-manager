import hashlib
import io
import sys

import pytest

from lim import catalog, cli
from lim.cli import Command
from lim.core import system
from lim.core.errors import LimError
from lim.image.initramfs.update import running
from lim.image.initramfs.update.options import CHECK_FAILED, BootUpdateOptions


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


@pytest.mark.parametrize(("flags", "code"), [([], 1), (["--check"], 2)])
def test_a_failed_boot_update_check_exits_apart_from_outdated(monkeypatch, flags, code):
    def failing(*_arguments):
        raise LimError("lsinitramfs is missing")

    monkeypatch.setitem(cli.COMMANDS, "boot-update", Command(failing, "d", needs_root=False))
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--type", "boot-update", "--auto-confirm", *flags])
    assert excinfo.value.code == code


def test_a_binary_key_file_fails_the_check_instead_of_reporting_outdated(monkeypatch, tmp_path):
    (tmp_path / "etc").mkdir()
    (tmp_path / "etc/mkinitcpio.conf").write_text("HOOKS=(base dropbear)\n")
    monkeypatch.setattr(running, "ROOT", tmp_path)
    monkeypatch.setattr(system, "ensure_root", lambda: None)
    key = tmp_path / "id.pub"
    key.write_bytes(b"\xff\xfe\x00")
    argv = ["--type", "boot-update", "--auto-confirm", "--running-system", "--check"]
    with pytest.raises(SystemExit) as excinfo:
        cli.main([*argv, "--authorized-key", str(key)])
    assert excinfo.value.code == CHECK_FAILED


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


def _receiving(seen):
    return Command(lambda options, _mode: seen.append(options), "d", needs_root=False)


def test_boot_update_receives_its_options(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setitem(cli.COMMANDS, "boot-update", _receiving(seen))
    key = tmp_path / "k.pub"
    cli.main(["--type", "boot-update", "--auto-confirm", "--check", "--authorized-key", str(key)])
    assert seen == [
        BootUpdateOptions(
            check=True,
            add_tor_unlock=False,
            authorized_keys=(key,),
            replace_authorized_keys=False,
            rotate_onion=False,
            rotate_host_keys=False,
            rotate_system_host_keys=False,
            unlock_target=None,
        )
    ]


def test_boot_update_passes_the_cutover_and_target_flags(monkeypatch):
    seen = []
    monkeypatch.setitem(cli.COMMANDS, "boot-update", _receiving(seen))
    argv = ["--rotate-host-keys", "--rotate-system-host-keys", "--unlock-target", "pi"]
    cli.main(["--type", "boot-update", "--auto-confirm", *argv])
    assert (seen[0].rotate_system_host_keys, seen[0].unlock_target) == (True, "pi")


def test_boot_update_flags_need_the_boot_update_type(monkeypatch):
    monkeypatch.setitem(cli.COMMANDS, "lock", Command(lambda: None, "d", needs_root=False))
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--type", "lock", "--auto-confirm", "--rotate-onion"])
    assert excinfo.value.code == 2
