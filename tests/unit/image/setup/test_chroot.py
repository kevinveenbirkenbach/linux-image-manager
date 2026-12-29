import contextlib
import os
import signal
import subprocess
import sys
from unittest import mock

import pytest

from lim.core import device as device_module
from lim.core import runner
from lim.core.device import Device
from lim.core.errors import LimError
from lim.image import chroot
from lim.image import session as image_session
from lim.image.session import ImageSession

REAL_RUN = runner.run
PROBE = "/usr/bin/env"
SHELL = "/bin/bash -c exit"


@pytest.fixture
def session(tmp_path, monkeypatch):
    qemu = tmp_path / "host/qemu-arm-static"
    qemu.parent.mkdir()
    qemu.touch()
    monkeypatch.setattr(image_session, "QEMU_SOURCE", qemu)
    session = ImageSession(Device("sda"))
    session.root_mount_path = tmp_path / "root"
    session.root_mount_path.mkdir()
    return session


@pytest.fixture
def foreign_image(monkeypatch):
    asked = []
    monkeypatch.setattr(image_session.crossarch, "image_architecture", lambda _root: "armv7")
    monkeypatch.setattr(image_session.crossarch, "ensure_ready", asked.append)
    return asked


def test_an_image_this_machine_runs_needs_no_qemu(session, fake_runner, foreign_image):
    fake_runner.success_by_fragment[PROBE] = True
    session.offer_qemu()
    session.copy_qemu()
    assert foreign_image == []
    assert fake_runner.find("cp") == []


@pytest.mark.usefixtures("fake_runner")
def test_qemu_is_offered_for_the_processor_of_the_image(session, foreign_image):
    session.offer_qemu()
    assert foreign_image == ["armv7"]


def test_a_foreign_image_gets_qemu_without_a_question(
    session, fake_runner, foreign_image, monkeypatch
):
    def runs_once_copied(cmd, **_options):
        return bool(fake_runner.find("cp")) and PROBE in " ".join(cmd)

    monkeypatch.setattr(runner, "succeeds", runs_once_copied)
    session.copy_qemu()
    target = session.root_mount_path / "usr/bin/qemu-arm-static"
    assert foreign_image == []
    assert fake_runner.commands()[-1] == ["cp", str(image_session.QEMU_SOURCE), str(target)]


@pytest.mark.usefixtures("fake_runner", "foreign_image")
def test_an_image_that_never_runs_is_refused(session):
    with pytest.raises(LimError, match="cannot run the programs"):
        session.copy_qemu()


@pytest.mark.usefixtures("foreign_image")
def test_qemu_copy_refuses_an_image_symlink(session, fake_runner):
    (session.root_mount_path / "usr").symlink_to("/usr")
    with pytest.raises(LimError, match="symlink"):
        session.copy_qemu()
    assert fake_runner.find("cp") == []


def test_a_program_in_the_image_never_sees_the_temporary_folder_of_the_host(monkeypatch):
    monkeypatch.setenv("TMPDIR", "/only/on/the/host")
    inside = image_session.in_chroot("/image", ["/usr/bin/env"])[2:]
    printed = subprocess.run(inside, capture_output=True, text=True, check=True).stdout
    names = {line.partition("=")[0] for line in printed.splitlines()}
    assert "PATH" in names
    assert "TMPDIR" not in names


@pytest.fixture
def plugged_image(monkeypatch):
    opened = mock.MagicMock()
    monkeypatch.setattr(device_module, "select_whole_disk", lambda: Device("sdz"))
    monkeypatch.setattr(device_module, "is_block_device", lambda _path: True)
    monkeypatch.setattr(chroot, "ImageSession", opened)
    return opened.return_value


@pytest.mark.usefixtures("no_plan")
def test_chroot_opens_a_shell_without_a_plan(plugged_image, fake_runner):
    fake_runner.success_by_fragment[SHELL] = True
    chroot.run_chroot()
    assert fake_runner.chroot_steps() == [["/bin/bash", "-c", "exit"], ["/bin/bash"]]
    steps = [name for name, *_ in plugged_image.method_calls]
    assert steps[steps.index("make_working_folder") :] == [
        "make_working_folder",
        "make_mount_folders",
        "decrypt_root",
        "mount_partitions",
        "mount_chroot_binds",
        "offer_qemu",
        "copy_qemu",
        "copy_resolv_conf",
        "destructor",
    ]


@pytest.mark.usefixtures("plugged_image", "fake_runner")
def test_the_warning_that_the_disk_gets_root_rights_comes_before_the_disk_question(
    monkeypatch, capsys
):
    def leave_at_the_question():
        assert "[WARNING]" in capsys.readouterr().out
        raise LimError("no disk chosen")

    monkeypatch.setattr(device_module, "select_whole_disk", leave_at_the_question)
    with pytest.raises(LimError, match="no disk chosen"):
        chroot.run_chroot()


@pytest.mark.usefixtures("fake_runner")
def test_an_image_without_a_shell_is_a_failure(plugged_image, capsys):
    with pytest.raises(LimError, match="/bin/bash"):
        chroot.run_chroot()
    assert "[SUCCESS]" not in capsys.readouterr().out
    plugged_image.destructor.assert_called_once_with()


@pytest.mark.parametrize(("encrypted", "needed"), [(True, ["cryptsetup"]), (False, [])])
def test_only_an_encrypted_image_needs_cryptsetup(
    plugged_image, fake_runner, capsys, encrypted, needed
):
    fake_runner.success_by_fragment[SHELL] = True
    plugged_image.root_is_luks.return_value = encrypted
    chroot.run_chroot()
    assert fake_runner.required == needed
    assert ("locks" in capsys.readouterr().out) is encrypted


def test_leaving_the_shell_after_a_failed_command_is_no_failure(
    plugged_image, fake_runner, monkeypatch
):
    fake_runner.success_by_fragment[SHELL] = True

    def last_command_failed(cmd, *, check, **_options):
        assert check is False
        return subprocess.CompletedProcess(cmd, 1)

    monkeypatch.setattr(runner, "run", last_command_failed)
    chroot.run_chroot()
    plugged_image.destructor.assert_called_once_with()


@pytest.mark.parametrize(
    ("number", "ends"),
    [(signal.SIGINT, contextlib.nullcontext()), (signal.SIGTERM, pytest.raises(KeyboardInterrupt))],
)
def test_only_a_ctrl_c_typed_in_the_shell_is_no_failure(
    plugged_image, fake_runner, monkeypatch, number, ends
):
    fake_runner.success_by_fragment[SHELL] = True
    send = f"import os, time; os.kill({os.getpid()}, {int(number)}); time.sleep(0.1)"
    run = [sys.executable, "-c", send]
    monkeypatch.setattr(runner, "run", lambda _shell, **_options: REAL_RUN(run))
    with ends:
        chroot.run_chroot()
    plugged_image.destructor.assert_called_once_with()


def test_a_disk_without_an_image_is_refused_before_it_is_unlocked(
    plugged_image, fake_runner, monkeypatch
):
    monkeypatch.setattr(device_module, "is_block_device", lambda _path: False)
    with pytest.raises(LimError, match="no image"):
        chroot.run_chroot()
    assert fake_runner.commands() == []
    plugged_image.decrypt_root.assert_not_called()


def test_the_clean_up_unmounts_nothing_that_was_never_mounted(session, fake_runner):
    session.boot_mount_path = session.root_mount_path.with_name("boot")
    session.boot_mount_path.mkdir()
    session.destructor()
    assert fake_runner.find("umount") == []


def test_a_second_ctrl_c_does_not_stop_the_clean_up(session, fake_runner, monkeypatch):
    def interrupted(cmd, **options):
        os.kill(os.getpid(), signal.SIGINT)
        return fake_runner.run(cmd, **options)

    fake_runner.outputs["-s TYPE"] = "crypto_LUKS"
    monkeypatch.setattr(runner, "run", interrupted)
    session.root_mapper_name = "image"
    session.opened_root_mapping = True
    session.destructor()
    assert fake_runner.find("rmdir")
    assert fake_runner.find("luksClose", "image")
