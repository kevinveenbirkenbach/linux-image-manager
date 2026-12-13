import os
import pwd

import pytest

from lim.core import system
from lim.image.initramfs.update import run as boot_update


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    owner = pwd.struct_passwd(("op", "x", os.getuid(), os.getgid(), "", str(home), "/bin/sh"))
    monkeypatch.setattr(system, "real_home", lambda: home)
    monkeypatch.setattr(system, "real_user", lambda: "op")
    monkeypatch.setattr(boot_update.pwd, "getpwnam", lambda _name: owner)
    return home
