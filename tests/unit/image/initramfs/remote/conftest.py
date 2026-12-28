import pytest

from lim.core import ui
from lim.image.initramfs.update import register, remote
from tests.unit.image.initramfs.remote._fakes import (
    FULL_LISTING,
    RECEIVED_KEY,
    FakeSsh,
    Watched,
    pinned_record,
    rebuilds_images,
)


@pytest.fixture
def remote_home(home):
    pinned_record(home)
    return home


@pytest.fixture
def received_key(tmp_path, monkeypatch):
    path = tmp_path / "answer-key"
    path.write_text(RECEIVED_KEY)
    monkeypatch.setattr(register, "KEY_FILE", path)
    request = tmp_path / "request-token"
    request.write_text("request of this test")
    monkeypatch.setattr(register, "REQUEST_FILE", request)


@pytest.fixture
def fake_ssh(monkeypatch):
    fake = FakeSsh()
    monkeypatch.setattr(remote, "capture", fake.capture)
    monkeypatch.setattr(remote.runner, "stream", fake.stream)
    monkeypatch.setattr(ui, "at_a_terminal", lambda: True)
    return fake


@pytest.fixture
def watched(tmp_path, fake_runner, monkeypatch):
    rebuilds_images(monkeypatch)
    fake_runner.outputs["lsinitramfs"] = FULL_LISTING
    return Watched(tmp_path)
