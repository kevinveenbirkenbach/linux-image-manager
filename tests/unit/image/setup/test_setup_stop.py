import os
import signal

import pytest

from lim.core import runner, system
from lim.core.device import Device
from lim.core.errors import LimError
from lim.image.initramfs.initramfs_tools import (
    INITRAMFS_CONF_PATH,
    InitramfsToolsBackend,
)
from lim.image.plan import ImagePlan
from lim.image.session import ImageSession
from tests.unit.image.initramfs.boot_update_image import stopped_at_every_line


@pytest.mark.usefixtures("quiet_signals")
def test_a_termination_while_the_initramfs_is_updated_ends_the_build(tmp_path, monkeypatch):
    conf = tmp_path / INITRAMFS_CONF_PATH
    conf.parent.mkdir(parents=True)
    conf.write_text("MODULES=most\n")

    def run(cmd, **_options):
        if "-c" in cmd:
            raise LimError("update-initramfs -c failed")
        if "-u" in cmd:
            with system.finish_first():
                os.kill(os.getpid(), signal.SIGTERM)

    monkeypatch.setattr(runner, "run", run)
    with pytest.raises(KeyboardInterrupt):
        InitramfsToolsBackend().configure_initramfs(ImagePlan(distribution="raspios"), tmp_path)


def test_a_stop_at_any_line_after_the_decryption_still_closes_the_root(fake_runner):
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
