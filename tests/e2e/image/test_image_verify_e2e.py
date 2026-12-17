import hashlib

import pytest

from lim import catalog
from lim.core.errors import LimError
from lim.image.acquire import choosers, transfer, verify
from lim.image.plan import ImagePlan
from tests.e2e.image import prerequisites
from tests.e2e.image.source import artifacts
from tests.e2e.image.stage import ARCH_RPI_VERSION, MANJARO_RELEASE

pytestmark = [pytest.mark.e2e, prerequisites.verify_tools()]

PROXY_VARIABLES = ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY")
TARBALL = b"stand-in for an Arch Linux ARM root filesystem tarball\n"


@pytest.fixture
def acquire(world, tmp_path, monkeypatch, answers):
    monkeypatch.setenv("GNUPGHOME", str(world.lim_gnupg))
    for name in PROXY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setitem(catalog._SOURCE, "catalog", catalog._SOURCE["catalog"])
    folder = tmp_path / "cache"
    folder.mkdir()

    def download_and_verify(*choices: str) -> None:
        path = world.catalog()
        catalog.use_catalog(path, hashlib.sha256(path.read_bytes()).hexdigest())
        plan = ImagePlan()
        plan.image_folder = folder
        answers(*choices)
        choosers.choose_linux_image(plan)
        transfer.download_image(plan, force_prompt=False)
        verify.verify_image(plan)

    return download_and_verify


def test_signed_tarball_is_accepted_with_the_key_fetched_from_the_keyserver(world, acquire):
    world.publish_arch(TARBALL, TARBALL, world.signer)
    acquire("arch", ARCH_RPI_VERSION)
    assert world.downloaded() == [world.arch_image, f"{world.arch_image}.sig"]
    assert world.mirror.key_lookups()


def test_tampered_tarball_is_refused(world, acquire):
    world.publish_arch(TARBALL, TARBALL + b"tampered\n", world.signer)
    with pytest.raises(LimError, match="Signature verification failed"):
        acquire("arch", ARCH_RPI_VERSION)


def test_signature_of_an_unpinned_key_is_refused(world, acquire, foreign_signer):
    world.publish_arch(TARBALL, TARBALL, foreign_signer)
    with pytest.raises(LimError, match="Signature verification failed"):
        acquire("arch", ARCH_RPI_VERSION)


def test_disk_image_with_the_pinned_checksum_is_accepted(world, acquire, tmp_path):
    image = artifacts.disk_image_xz(tmp_path / "disk.img.xz", tmp_path).read_bytes()
    world.publish_disk(image, image)
    acquire("manjaro", "gnome", MANJARO_RELEASE)
    assert world.downloaded() == [world.disk_image]


def test_disk_image_with_another_checksum_is_refused(world, acquire, tmp_path):
    image = artifacts.disk_image_xz(tmp_path / "disk.img.xz", tmp_path).read_bytes()
    world.publish_disk(image + b"\0", image)
    with pytest.raises(LimError, match="Verification failed"):
        acquire("manjaro", "gnome", MANJARO_RELEASE)
