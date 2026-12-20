import pytest

from lim.image.initramfs.update import remote
from tests.unit.image.initramfs.remote.fakes import FakeSsh


@pytest.fixture
def fake_ssh(monkeypatch):
    fake = FakeSsh()
    monkeypatch.setattr(remote, "capture", fake.capture)
    monkeypatch.setattr(remote, "stream", fake.stream)
    return fake
