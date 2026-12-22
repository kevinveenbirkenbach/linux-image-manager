from unittest import mock

import pytest

from lim.core import device as device_module
from lim.core.device import Device
from lim.image import backup, chroot


@pytest.mark.usefixtures("no_plan")
def test_backup_image_is_created_root_only_before_dd_writes(
    monkeypatch, tmp_path, fake_runner, answers
):
    monkeypatch.setattr(device_module, "select_device", lambda: Device("sdz"))
    output_file = f"{tmp_path}/disk.img"
    answers(str(tmp_path / "disk"), "")

    backup.run_backup()

    commands = fake_runner.commands()
    create = ["install", "-m", "0600", "/dev/null", output_file]
    copy = fake_runner.find("dd", "if=/dev/sdz", f"of={output_file}")[0]
    assert commands.index(create) < commands.index(copy)
    assert (create, True) in fake_runner.sudo_log


@pytest.mark.usefixtures("no_plan")
def test_chroot_opens_a_shell_without_a_plan(monkeypatch, fake_runner):
    monkeypatch.setattr(device_module, "select_device", lambda: Device("sdz"))
    monkeypatch.setattr(chroot, "ImageSession", mock.MagicMock())
    chroot.run_chroot()
    assert [cmd[0] for cmd in fake_runner.commands()] == ["chroot"]
