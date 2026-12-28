from types import SimpleNamespace

import pytest

from tests.e2e.fixtures.account_fake import FailingAccountRun
from tests.e2e.image import _answers, _stage


def _world(tmp_path) -> _stage.World:
    return _stage.World(
        SimpleNamespace(url="http://127.0.0.1:1", keyserver="hkp://127.0.0.1:1", keys={}),
        SimpleNamespace(fingerprint="0" * 40),
        tmp_path / "gnupg",
        tmp_path,
        "token",
        "0" * 64,
    )


def test_guided_lim_runs_as_a_throwaway_account_removed_although_lim_fails(tmp_path, monkeypatch):
    run = FailingAccountRun(monkeypatch, "", RuntimeError("guided step failed"))
    with pytest.raises(RuntimeError, match="guided step failed"):
        _world(tmp_path).converse_throwaway(
            [], _answers.guided_arch("/dev/loop9", str(tmp_path / "key.pub")), 1
        )
    run.assert_ran_as_a_removed_throwaway()
