import pytest

from tests._keys import PUBLIC_KEY
from tests.e2e.image import _answers, _blockdev, _prerequisites

pytestmark = [
    pytest.mark.e2e_root,
    _prerequisites.root_tools(),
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
    path.write_text(PUBLIC_KEY)
    return str(path)


@_prerequisites.cross_arch_ready()
@pytest.mark.parametrize("tampered", [True, False], ids=["tampered-tarball", "foreign-signer"])
def test_image_flow_refuses_an_unauthentic_tarball_before_touching_the_device(
    world, target, foreign_signer, public_key, tampered
):
    served = TARBALL + b"tampered\n" if tampered else TARBALL
    world.publish_arch(TARBALL, served, world.signer if tampered else foreign_signer)
    steps = _answers.arch_image(target, public_key, "n")
    outcome = world.converse(["--type", "image"], steps, REFUSAL_TIMEOUT)
    _refused(outcome, "Signature verification failed")
    assert _blockdev.is_untouched(target)


def test_image_flow_refuses_a_disk_image_with_another_checksum(world, target):
    world.publish_disk(b"served disk image\n", b"pinned disk image\n")
    steps = _answers.disk_image(target)
    _refused(world.converse(["--type", "image"], steps, REFUSAL_TIMEOUT), "Verification failed")
    assert _blockdev.is_untouched(target)


@pytest.mark.parametrize(
    ("steps", "distribution"),
    [
        (_answers.encrypted_disk_image, "manjaro"),
        (_answers.encrypted_retropie_image, "retropie"),
    ],
)
def test_image_flow_refuses_to_encrypt_an_image_it_cannot_boot(world, target, steps, distribution):
    world.publish_disk(b"pinned disk image\n", b"pinned disk image\n")
    outcome = world.converse(["--type", "image"], steps(target), REFUSAL_TIMEOUT)
    _refused(outcome, f"lim --type image cannot encrypt {distribution}")
    assert world.downloaded() == []
    assert _blockdev.is_untouched(target)


@_prerequisites.cross_arch_ready()
def test_guided_default_refuses_a_tampered_tarball_before_erasing(world, target, public_key):
    world.publish_arch(TARBALL, TARBALL + b"tampered\n", world.signer)
    steps = _answers.guided_arch(target, public_key)
    outcome = _refused(
        world.converse_throwaway([], steps, REFUSAL_TIMEOUT), "Signature verification failed"
    )
    assert "Selected command: guided" in outcome.output
    assert _blockdev.is_untouched(target)
