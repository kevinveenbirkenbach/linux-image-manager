import os
import pwd
from types import SimpleNamespace

import pytest

from lim.core import device as device_module
from lim.core import runner
from lim.core.errors import LimError
from lim.image import setup, wizard
from lim.image.acquire import cache, transfer
from lim.image.plan import ImagePlan
from lim.image.security.tang.options import NO_TANG
from tests.unit.image.wizard._wizard_stubs import stub_image_steps

NAME = "pi.iso"


@pytest.fixture
def owner(tmp_path, monkeypatch):
    home = tmp_path / "kevin"
    home.mkdir()
    monkeypatch.setenv("SUDO_USER", "kevin")
    monkeypatch.setattr(cache.pwd, "getpwnam", lambda _name: SimpleNamespace(pw_dir=str(home)))
    return home


@pytest.fixture
def new_plan(owner):
    plan = ImagePlan(base_download_url="http://h/", image_name=NAME)
    assert cache.prepare_image_folder(plan) == owner.name
    return plan


def _refuse() -> None:
    raise LimError("sda is in use")


def _choose_raspios(plan: ImagePlan) -> None:
    plan.distribution = "raspios"


def test_image_leaves_nothing_behind_when_the_disk_is_refused(owner, monkeypatch):
    monkeypatch.setattr(setup.system, "is_root", lambda: True)
    monkeypatch.setattr(device_module, "select_unmounted_device", _refuse)
    with pytest.raises(LimError, match="sda is in use"):
        setup.run_setup(NO_TANG)
    assert list(owner.iterdir()) == []


def test_guided_leaves_nothing_behind_when_the_disk_is_refused(owner, answers, monkeypatch):
    find_folder = cache.prepare_image_folder
    stub_image_steps(monkeypatch, _choose_raspios, pwd.getpwuid(os.getuid()))
    monkeypatch.setattr(cache, "prepare_image_folder", find_folder)
    monkeypatch.setattr(wizard, "_select_target", _refuse)
    monkeypatch.setattr(cache.pwd, "getpwnam", lambda _name: SimpleNamespace(pw_dir=str(owner)))
    answers("y")
    with pytest.raises(LimError, match="sda is in use"):
        wizard.run_guided(None, auto_confirm=False)
    assert list(owner.iterdir()) == []


def test_the_folder_is_there_when_the_owner_copies_an_image_into_it(new_plan, answers):
    def copy_and_type_the_name() -> str:
        (new_plan.image_folder / NAME).touch()
        return NAME

    answers(copy_and_type_the_name)
    setup._choose_other(new_plan)
    assert new_plan.image_path.is_file()


def test_the_folder_is_there_when_the_image_is_downloaded(new_plan, monkeypatch):
    monkeypatch.setattr(runner, "run", lambda *_cmd, **_options: new_plan.image_path.touch())
    transfer.download_image(new_plan, again=False)
    assert new_plan.image_path.is_file()
