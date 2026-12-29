import pytest

from tests._keys import PUBLIC_KEY
from tests.e2e.image import _prerequisites
from tests.e2e.image.flow._steps import NEW_KEY, boot_update, copied_root, flash_arch
from tests.e2e.image.source import _artifacts

pytestmark = [
    pytest.mark.e2e_root,
    _prerequisites.root_tools(),
    _prerequisites.raspberry_chroot(),
    pytest.mark.usefixtures("image_cache"),
]


def test_the_passphrase_opens_the_disk_and_brings_in_a_new_ssh_key(world, target, tmp_path):
    flash_arch(world, target, tmp_path, _artifacts.stand_ins(), "n")
    with copied_root(target, tmp_path / "before") as root:
        assert (root / "etc/dropbear/root_key").read_text() == PUBLIC_KEY
    new_key = tmp_path / "new.pub"
    new_key.write_text(NEW_KEY)

    flags = ["--replace-authorized-keys", "--authorized-key", str(new_key)]
    outcome = boot_update(world, target, tmp_path / "home", flags)

    assert outcome.returncode == 0, outcome.output
    with copied_root(target, tmp_path / "after") as root:
        assert (root / "etc/dropbear/root_key").read_text() == NEW_KEY
