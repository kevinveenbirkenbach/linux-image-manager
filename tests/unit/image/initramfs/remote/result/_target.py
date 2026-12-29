import argparse
import contextlib
import io
import tarfile

import pytest

from lim.core.errors import LimError
from lim.image.initramfs.update import options, register, remote, running
from lim.image.security import unlock
from tests.unit.image.initramfs._boot_update_image import KEPT_ONION, make_options
from tests.unit.image.initramfs.remote._fakes import (
    FULL_LISTING,
    LOCAL_MODE,
    rebuilds_images,
    remote_command,
    remote_mode,
    running_root,
)

MODE = remote_mode("pi", KEPT_ONION, "op")
ROTATE = {"rotate_host_keys": True}


class Target:
    def __init__(self, tmp_path, fake_ssh, fake_runner, monkeypatch):
        self.backend, self.root = running_root(tmp_path)
        self.folder = tmp_path / "sent"
        self.folder.mkdir()
        self.fake_ssh, self.fake_runner, self.monkeypatch = fake_ssh, fake_runner, monkeypatch
        self.disturbed = False
        self.output = ""
        rebuilds_images(monkeypatch)
        fake_runner.outputs["lsinitramfs"] = FULL_LISTING
        fake_runner.outputs["dropbearkey"] = "ssh-ed25519 AAAAdropbear root@pi\n"
        monkeypatch.setattr(running, "ROOT", self.root)
        monkeypatch.setattr(running, "BACKUP_PARENT", tmp_path / "backups")
        monkeypatch.setattr(remote.runner, "stream", self.stream)

    def _unpack(self, name, attribute):
        with tarfile.open(fileobj=io.BytesIO(self.fake_ssh.uploads[-1])) as archive:
            data = archive.extractfile(name).read()
        path = self.folder / name
        path.write_bytes(data)
        self.monkeypatch.setattr(register, attribute, path)

    def stream(self, argv, *, with_errors):
        assert not with_errors
        command = remote_command(argv)
        if command[:2] == ["sudo", "reboot"]:
            return 0, ""
        self._unpack(register.KEY_FILE.name, "KEY_FILE")
        self._unpack(register.REQUEST_FILE.name, "REQUEST_FILE")
        parser = argparse.ArgumentParser()
        parser.add_argument("--auto-confirm", action="store_true")
        options.add_arguments(parser)
        flags = command[command.index("--auto-confirm") :]
        printed = io.StringIO()
        code = 0
        with contextlib.redirect_stdout(printed):
            try:
                running.run_running_system(options.from_args(parser.parse_args(flags)), LOCAL_MODE)
            except SystemExit as exc:
                code = exc.code
        self.output = printed.getvalue()
        if self.disturbed:
            return code, self.output.replace("lim:", "lim:Broadcast message\r\n", 1)
        return code, self.output

    def rotations(self):
        return len(self.fake_runner.find("dropbearkey", "-t"))


def lose_the_result(target, **flags):
    target.disturbed = True
    with pytest.raises(LimError, match="no result arrived"):
        remote.update_remote(make_options(**flags), MODE)
    target.disturbed = False


def pending(home):
    return list(unlock.records_dir(home).glob("*.pending"))
