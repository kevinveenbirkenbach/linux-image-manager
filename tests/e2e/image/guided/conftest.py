import pytest

from tests.e2e.fixtures import account
from tests.e2e.image.guided import _guided_build


@pytest.fixture
def operator():
    with account.throwaway() as user:
        yield user


@pytest.fixture
def public_key(tmp_path):
    path = tmp_path / "id_ed25519.pub"
    path.write_text(_guided_build.PUBLIC_KEY)
    return path
