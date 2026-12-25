import tempfile
from unittest import mock

import pytest

from lim import cli
from lim.core import device as device_module
from lim.core import fsutil, system
from lim.core.device import Device
from lim.core.errors import LimError
from lim.image import setup, wizard
from lim.image.initramfs.update import files
from lim.image.plan import DiskAnswers
from lim.image.session import ImageSession

GUIDED_STEPS = (
    "verify",
    "configure_encryption",
    "install_packages",
    "populate_pacman_keys",
    "_build_authorized_keys",
    "_apply_system_config",
    "_configure_login_user",
    "_save_unlock_record",
    "get_backend",
    "_print_summary",
)


@pytest.fixture
def machine(monkeypatch, tmp_path, fake_runner):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(system, "is_root", lambda: True)
    monkeypatch.setattr(fsutil, "may_be_mounted", lambda _path: True)
    for name in ("select_whole_disk", "select_unmounted_device"):
        monkeypatch.setattr(device_module, name, lambda: Device("sda"))
    fake_runner.outputs["-s TYPE"] = "crypto_LUKS"
    fake_runner.outputs["-s UUID"] = "uuid-1"
    return fake_runner


def _write(_plan, session: ImageSession) -> None:
    device_module.start_writing(session.device, device_module.ERASED)
    session.decrypt_root()


def _prepare_guided(monkeypatch, _machine) -> None:
    for step in GUIDED_STEPS:
        monkeypatch.setattr(wizard, step, mock.MagicMock())
    monkeypatch.setattr(wizard, "transfer", mock.MagicMock(transfer_image=_write))
    plugged = device_module.plugged_disk(Device("sda"))
    monkeypatch.setattr(wizard, "_collect", lambda *_a, **_k: mock.MagicMock(device=plugged))


def _prepare_image(monkeypatch, _machine) -> None:
    disk = DiskAnswers(written=True, passphrase=None, wipe=False, zeros=0)
    monkeypatch.setattr(setup, "_choose_image", lambda _plan: None)
    monkeypatch.setattr(setup.questions, "ask_download_again", lambda _plan: False)
    monkeypatch.setattr(setup, "_ask_about_the_disk", lambda *_a: disk)
    monkeypatch.setattr(setup.verify, "verify_image", lambda _plan: None)
    monkeypatch.setattr(setup.transfer, "transfer_image", _write)


def _prepare_chroot(monkeypatch, machine) -> None:
    monkeypatch.setattr(device_module, "is_block_device", lambda _path: True)
    machine.success_by_fragment["/usr/bin/env"] = True
    machine.success_by_fragment["/bin/bash -c exit"] = True


@pytest.fixture(params=["guided", "image", "chroot"])
def ended(request, monkeypatch, machine, answers, capsys):
    prepare = {"guided": _prepare_guided, "image": _prepare_image, "chroot": _prepare_chroot}
    prepare[request.param](monkeypatch, machine)

    def run() -> tuple[int, str]:
        answers("sda")
        try:
            cli.main(["--type", request.param, "--auto-confirm"])
        except SystemExit as end:
            return end.code, capsys.readouterr().out
        return 0, capsys.readouterr().out

    return run


@pytest.mark.usefixtures("machine")
def test_a_disk_that_is_closed_after_the_work_is_a_success(ended):
    assert ended()[0] == 0


@pytest.mark.parametrize(
    ("fails", "warning"),
    [("umount", "is still mounted"), ("luksClose", "cryptsetup close linux-image-manager-uuid-1")],
)
def test_a_disk_that_stays_open_after_the_work_is_a_failure(ended, machine, fails, warning):
    machine.failures.add(fails)
    code, said = ended()
    assert code == 1
    assert said.index(warning) < said.index("The work is done, but /dev/sda is still mounted or")
    assert "SUCCESS]: /dev" not in said
    assert "not finished" not in said
    assert machine.find("rmdir") != []
    assert len(machine.find("luksClose")) == 1


def test_a_failure_of_the_work_is_not_hidden_by_one_of_the_clean_up(ended, machine):
    machine.failures |= {"luksOpen", "umount"}
    code, said = ended()
    assert code == 1
    assert "[ERROR]: /dev/sda2 was not unlocked." in said
    assert "is still mounted" in said
    assert "The work is done" not in said


@pytest.fixture
def unlocked(machine):
    session = ImageSession(Device("sda"))
    session.decrypt_root()
    assert machine.find("luksOpen")
    return session


def test_a_disk_that_was_pulled_out_is_not_passed_over(unlocked, machine):
    machine.outputs["-s TYPE"] = ""
    machine.failures.add("luksClose")
    with pytest.raises(LimError, match="The work is done, but /dev/sda is still"):
        unlocked.destructor()


def test_an_old_boot_side_does_not_hide_that_the_disk_stays_open(unlocked, machine):
    machine.failures.add("luksClose")

    def check() -> None:
        try:
            files.end_check("/dev/sda", current=False)
        finally:
            unlocked.destructor()

    with pytest.raises(LimError, match="The work is done, but /dev/sda is still"):
        check()
