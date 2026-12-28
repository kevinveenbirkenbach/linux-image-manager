import os
import signal
import tempfile
from pathlib import Path

import pytest

from lim import cli
from lim.core import device as device_module
from lim.core import fsutil, runner, system
from lim.core.device import Device
from lim.core.errors import LimError
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.session import ImageSession
from tests.unit.image.initramfs._boot_update_image import (
    signal_before,
    stopped_at_every_line,
)


@pytest.mark.usefixtures("quiet_signals")
def test_a_termination_while_the_initramfs_is_updated_ends_the_build(tmp_path, monkeypatch):
    def run(cmd, **_options):
        if "-c" in cmd:
            raise LimError("update-initramfs -c failed")
        if "update-initramfs -u" in " ".join(cmd):
            with system.finish_first():
                os.kill(os.getpid(), signal.SIGTERM)

    monkeypatch.setattr(runner, "run", run)
    with pytest.raises(KeyboardInterrupt):
        InitramfsToolsBackend().create_initramfs(tmp_path)


def test_a_stop_at_any_line_after_the_decryption_still_closes_the_root(fake_runner, monkeypatch):
    monkeypatch.setattr(Path, "exists", lambda _mapper: bool(fake_runner.find("luksOpen")))
    fake_runner.outputs["-s TYPE"] = "crypto_LUKS"
    fake_runner.outputs["-s UUID"] = "uuid-1"
    sessions = []

    def decrypt():
        fake_runner.calls.clear()
        sessions.append(ImageSession(Device("sda")))
        sessions[-1].decrypt_root()

    ends = []
    for ended in stopped_at_every_line(ImageSession._open_root, decrypt):
        if fake_runner.find("luksOpen"):
            sessions[-1].destructor()
            assert fake_runner.find("luksClose")
            ends.append(ended)
    assert KeyboardInterrupt in ends


@pytest.mark.usefixtures("quiet_signals")
@pytest.mark.parametrize("number", [signal.SIGHUP, signal.SIGTERM])
def test_a_stop_between_two_commands_still_unmounts_the_image(
    tmp_path, fake_runner, monkeypatch, number
):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(system, "ensure_root", lambda: None)
    monkeypatch.setattr(device_module, "select_whole_disk", lambda: Device("sda"))
    monkeypatch.setattr(device_module, "is_block_device", lambda _path: True)
    monkeypatch.setattr(fsutil, "may_be_mounted", lambda _path: True)
    signal_before(monkeypatch, ImageSession, "offer_qemu", number)
    with pytest.raises(SystemExit):
        cli.main(["--type", "chroot", "--auto-confirm"])
    assert fake_runner.find("umount")
    assert not fake_runner.find("/bin/bash")
