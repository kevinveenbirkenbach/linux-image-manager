import pytest

from tests.unit.image.initramfs.remote._fakes import FULL_LISTING


@pytest.fixture
def fake_runner(fake_runner):
    fake_runner.defaults["lsinitramfs"] = FULL_LISTING
    fake_runner.defaults["lsinitcpio"] = FULL_LISTING
    return fake_runner
