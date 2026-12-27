from functools import partial
from unittest.mock import MagicMock

import pytest

from lim.image import raspberry, wizard
from lim.image.acquire import transfer, verify
from lim.image.plan import ImagePlan
from lim.image.security.tang.options import NO_TANG
from lim.packages import populate_pacman_keys

KEY_STEPS = [["pacman-key", "--init"], ["pacman-key", "--populate", "archlinuxarm"]]
KEYS, INSTALL, ENCRYPT = "populate_pacman_keys", "install_packages", "configure_encryption"


@pytest.mark.parametrize("distribution", ["arch", "manjaro"])
def test_pacman_gets_its_keys_in_order(tmp_path, fake_runner, distribution):
    populate_pacman_keys(distribution, tmp_path)
    assert fake_runner.chroot_steps() == KEY_STEPS
    assert len(fake_runner.commands()) == len(KEY_STEPS)


def test_an_apt_image_needs_no_pacman_keys(tmp_path, fake_runner):
    populate_pacman_keys("raspios", tmp_path)
    assert fake_runner.commands() == []


def _note(seen, name, *_args, **_kwargs):
    seen.append(name)


@pytest.fixture
def order(monkeypatch):
    seen = []

    def record(module, *names):
        for name in names:
            monkeypatch.setattr(module, name, partial(_note, seen, name))
        return seen

    return record


def test_guided_makes_the_keys_before_the_first_install(monkeypatch, order):
    monkeypatch.setattr(wizard, "ImageSession", MagicMock())
    order(transfer, "download_image", "transfer_image")
    order(verify, "verify_image")
    order(wizard, "_build_authorized_keys", "_apply_system_config", "_configure_login_user")
    seen = order(wizard, "_save_unlock_record", "_print_summary", KEYS, INSTALL, ENCRYPT)
    wizard._execute(ImagePlan(distribution="arch"), MagicMock())
    assert [step for step in seen if step in {KEYS, INSTALL, ENCRYPT}] == [KEYS, ENCRYPT, INSTALL]


def test_image_makes_the_keys_before_the_update_and_the_first_install(order):
    order(raspberry, "_ensure_image_mounted", "_seed_boot_uuid", "_configure_users_and_keys")
    seen = order(raspberry, "_configure_hostname", "_update_system", KEYS, INSTALL, ENCRYPT)
    plan = ImagePlan(distribution="arch", root_filesystem="btrfs", encrypt_system=True)
    raspberry.configure_raspberry_image(plan, MagicMock(), MagicMock(), NO_TANG)
    steps = [KEYS, "_update_system", INSTALL, ENCRYPT]
    assert [step for step in seen if step in steps] == steps
