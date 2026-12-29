import pytest

from lim.core.errors import LimError
from lim.image.initramfs.update import run as boot_update
from lim.image.security.tang.options import NO_TANG
from tests.unit.image.initramfs._boot_update_image import (
    digest,
    make_options,
    new_key_file,
)
from tests.unit.image.initramfs.offline import _plugged
from tests.unit.image.initramfs.remote._fakes import FULL_LISTING

pytestmark = pytest.mark.usefixtures("home")

DROPBEAR = "usr/sbin/dropbear\n"
KEYS = "root-Ab12/.ssh/authorized_keys\n"
TOR = "usr/bin/tor\n"
ONION_KEY = "etc/tor/onion/hs_ed25519_secret_key\n"
WITHOUT_TOR = FULL_LISTING.replace(TOR, "").replace(ONION_KEY, "")


@pytest.fixture
def lists(fake_runner):
    def _lists(listing):
        for lister in ("lsinitramfs", "lsinitcpio"):
            fake_runner.outputs[lister] = listing

    return _lists


@pytest.fixture(params=[_plugged.raspios, _plugged.arch], ids=["raspios", "arch"])
def without_tor(request, tmp_path, monkeypatch):
    backend, session, *_ = request.param(tmp_path, monkeypatch)
    _plugged.without_tor(backend, session)
    return backend, session


def _update(backend, session, key):
    options = make_options(authorized_keys=(key,))
    boot_update.update_image(options, session, backend, NO_TANG)


def _refused_with_the_old_keys(backend, session, key, lacking):
    keys = backend.authorized_keys_path(session.root_mount_path)
    before = digest(keys)
    with pytest.raises(LimError, match=rf"lacks {lacking}[\s\S]*restored the backup"):
        _update(backend, session, key)
    assert digest(keys) == before


@pytest.mark.parametrize(
    ("dropped", "lacking"),
    [(DROPBEAR, "dropbear"), (KEYS, "authorized_keys"), (TOR, "tor"), (ONION_KEY, "onion key")],
)
def test_an_initramfs_of_arch_that_lacks_a_part_restores_the_backup(
    tmp_path, monkeypatch, lists, dropped, lacking
):
    backend, session, image = _plugged.arch(tmp_path, monkeypatch)
    lists(FULL_LISTING.replace(dropped, ""))
    _refused_with_the_old_keys(backend, session, new_key_file(tmp_path), lacking)
    assert image.read_bytes() == b"old initramfs"


def test_a_complete_initramfs_of_arch_is_kept(tmp_path, monkeypatch, lists):
    backend, session, image = _plugged.arch(tmp_path, monkeypatch)
    lists(FULL_LISTING)
    _update(backend, session, new_key_file(tmp_path))
    assert image.read_bytes() == b"new initramfs"


def test_a_disk_without_tor_needs_no_tor_in_its_initramfs(tmp_path, without_tor, lists):
    backend, session = without_tor
    lists(WITHOUT_TOR)
    _update(backend, session, new_key_file(tmp_path))
    [image, *_] = backend.initramfs_images(session.root_mount_path, session.boot_mount_path)
    assert image.read_bytes() == b"new initramfs"


def test_a_disk_without_tor_still_needs_dropbear(tmp_path, without_tor, lists):
    backend, session = without_tor
    lists(WITHOUT_TOR.replace(DROPBEAR, ""))
    _refused_with_the_old_keys(backend, session, new_key_file(tmp_path), "dropbear")
