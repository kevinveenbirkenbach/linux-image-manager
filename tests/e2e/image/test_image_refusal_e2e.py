import pytest

from tests.e2e.image import answers, blockdev, prerequisites
from tests.e2e.image.stage import ARCH_RPI_VERSION, MANJARO_RELEASE

pytestmark = [
    pytest.mark.e2e_root,
    prerequisites.root_tools(),
    pytest.mark.usefixtures("image_cache"),
]

REFUSAL_TIMEOUT = 180
TARBALL = b"stand-in for an Arch Linux ARM root filesystem tarball\n"


def _refused(outcome, reason):
    assert outcome.returncode == 1, outcome.output
    assert reason in outcome.output
    return outcome


@pytest.fixture
def public_key(tmp_path):
    path = tmp_path / "id_ed25519.pub"
    path.write_text("ssh-ed25519 AAAA-stand-in-public-key lim-e2e\n")
    return str(path)


@pytest.mark.parametrize("tampered", [True, False], ids=["tampered-tarball", "foreign-signer"])
def test_image_flow_refuses_an_unauthentic_tarball_before_touching_the_device(
    world, target, foreign_signer, tampered
):
    served = TARBALL + b"tampered\n" if tampered else TARBALL
    world.publish_arch(TARBALL, served, world.signer if tampered else foreign_signer)
    steps = answers.image_choice(target, ["arch", ARCH_RPI_VERSION], encrypt=True)
    outcome = world.converse(["--type", "image"], steps, REFUSAL_TIMEOUT)
    _refused(outcome, "Signature verification failed")
    assert blockdev.is_untouched(target)


def test_image_flow_refuses_a_disk_image_with_another_checksum(world, target):
    world.publish_disk(b"served disk image\n", b"pinned disk image\n")
    steps = answers.image_choice(target, ["manjaro", "gnome", MANJARO_RELEASE], encrypt=False)
    _refused(world.converse(["--type", "image"], steps, REFUSAL_TIMEOUT), "Verification failed")
    assert blockdev.is_untouched(target)


def test_image_flow_refuses_to_encrypt_an_image_it_cannot_boot(world, target):
    world.publish_disk(b"pinned disk image\n", b"pinned disk image\n")
    steps = answers.distribution_choice(target, ["manjaro", "gnome", MANJARO_RELEASE], encrypt=True)
    outcome = world.converse(["--type", "image"], steps, REFUSAL_TIMEOUT)
    _refused(outcome, "lim --type image cannot encrypt manjaro")
    assert world.downloaded() == []
    assert blockdev.is_untouched(target)


@prerequisites.cross_arch_ready()
def test_guided_default_refuses_a_tampered_tarball_before_erasing(world, target, public_key):
    world.publish_arch(TARBALL, TARBALL + b"tampered\n", world.signer)
    steps = answers.guided_arch(target, public_key)
    outcome = _refused(
        world.converse_throwaway([], steps, REFUSAL_TIMEOUT), "Signature verification failed"
    )
    assert "Selected command: guided" in outcome.output
    assert blockdev.is_untouched(target)
