import argparse

import pytest

from lim import cli
from lim.image.security.tang.help import TANG_NOTES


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
        if action.option_strings and not isinstance(action, argparse._HelpAction)
    ]


@pytest.mark.parametrize("argv", [["--help"], ["--type", "boot-update", "--help"]])
def test_help_lists_every_option_the_parser_defines(capsys, argv):
    text = _help(capsys, argv)
    for action in _documented_options():
        assert action.option_strings[0] in text


def test_every_option_carries_a_help_text():
    for action in _documented_options():
        assert action.help, action.option_strings


@pytest.mark.parametrize("argv", [["--help"], ["--type", "boot-update", "--help"]])
def test_help_states_the_tamper_check_limits_and_the_accept_rule(capsys, argv):
    text = _help(capsys, argv)
    assert " ".join(TANG_NOTES.split()) in text
