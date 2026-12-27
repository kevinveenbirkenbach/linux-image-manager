import pytest

from lim.core import ui
from tests.unit.image.initramfs.remote.result._target import Target


@pytest.fixture
def target(remote_home, tmp_path, fake_ssh, fake_runner, monkeypatch):
    monkeypatch.setattr(ui, "confirm", lambda _question: False)
    machine = Target(tmp_path, fake_ssh, fake_runner, monkeypatch)
    machine.home = remote_home
    return machine
