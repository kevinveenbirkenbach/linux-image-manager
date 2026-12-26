import argparse
import re

import pytest

from lim import cli


def _help(capsys, argv):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(argv)
    assert exit_info.value.code == 0
    return " ".join(capsys.readouterr().out.split())


def _documented_options():
    parser = cli.build_parser()
    return [
        action
        for action in parser._actions
        if action.option_strings
        and action.help != argparse.SUPPRESS
        and not isinstance(action, argparse._HelpAction)
    ]


@pytest.mark.parametrize("argv", [["--help"], ["--type", "boot-update", "--help"]])
def test_help_lists_every_option_the_parser_defines(capsys, argv):
    text = _help(capsys, argv)
    for action in _documented_options():
        assert action.option_strings[0] in text


def test_every_option_carries_a_help_text():
    for action in _documented_options():
        assert action.help, action.option_strings


def _sections(capsys) -> dict[str, str]:
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    return {block.partition("\n")[0]: block for block in capsys.readouterr().out.split("\n\n")}


def test_help_starts_with_how_to_start_and_gives_each_command_one_sentence(capsys):
    headings = list(_sections(capsys))
    assert headings[0].startswith("usage: lim")
    assert headings[2:4] == ["Start here:", "Commands:"]
    text = _help(capsys, ["--help"])
    for name, command in cli.COMMANDS.items():
        assert f" {name} {command.description}" in text
        assert command.description.endswith(".")
        assert ". " not in command.description


def test_help_groups_the_flags_under_the_commands_that_take_them(capsys):
    sections = _sections(capsys)
    groups = {heading: block for heading, block in sections.items() if "options" in heading}
    for action in _documented_options():
        [heading] = [
            heading
            for heading, block in groups.items()
            if f"\n  {action.option_strings[0]}" in block
        ]
        named = [name for name in cli.COMMANDS if re.search(rf"(?<!\w){name}(?![\w-])", heading)]
        assert bool(named) is (heading != "options:"), heading
        assert named or action.dest in ("type", "auto_confirm")


@pytest.mark.parametrize(
    "argv",
    [["--profile", "pi4"], ["--check"], ["--rotate-onion"], ["--remote", "pi"]],
    ids=lambda argv: argv[0],
)
def test_a_flag_is_refused_by_a_command_its_heading_does_not_name(capsys, argv):
    with pytest.raises(SystemExit) as refused:
        cli.main(["--type", "lock", *argv])
    assert refused.value.code == 2
    assert "--type" in capsys.readouterr().err.partition("error:")[2]
