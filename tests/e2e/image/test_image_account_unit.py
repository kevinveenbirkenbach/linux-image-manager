import os
import pwd
from types import SimpleNamespace

import pytest

from tests.e2e.fixtures import account
from tests.e2e.image import answers, stage


def _world(tmp_path) -> stage.World:
    return stage.World(
        SimpleNamespace(url="http://127.0.0.1:1", keyserver="hkp://127.0.0.1:1", keys={}),
        SimpleNamespace(fingerprint="0" * 40),
        tmp_path / "gnupg",
        tmp_path,
        "token",
        "0" * 64,
    )


def test_guided_lim_runs_as_a_throwaway_account_removed_although_lim_fails(tmp_path, monkeypatch):
    sudo_calls = []
    dialogs = []

    def fake_sudo(argv, stdin):
        sudo_calls.append(argv)
        return ""

    def failing_dialog(argv, *, steps, env, timeout):
        dialogs.append(argv)
        raise RuntimeError("guided step failed")

    monkeypatch.setattr(account, "sudo", fake_sudo)
    monkeypatch.setattr(account, "run_dialog", failing_dialog)

    with pytest.raises(RuntimeError, match="guided step failed"):
        _world(tmp_path).converse_throwaway(
            [], answers.guided_arch("/dev/loop9", str(tmp_path / "key.pub")), 1
        )

    created = next(argv[-1] for argv in sudo_calls if argv[0] == "useradd")
    assert created != pwd.getpwuid(os.geteuid()).pw_name
    assert f"SUDO_USER={created}" in dialogs[0]
    assert sudo_calls[-1][0] == "userdel"
    assert created in sudo_calls[-1]
