import getpass
import os
import sys
from pathlib import Path

from lim.core import ui


def is_root() -> bool:
    return os.geteuid() == 0


def ensure_root() -> None:
    if is_root():
        return
    ui.info("Root privileges required. Re-executing with sudo...")
    script = str(Path(sys.argv[0]).resolve())
    os.execvp(  # noqa: S606  # nocheck: clean.tool-pragma -- sudo re-exec must replace the process
        "sudo", ["sudo", sys.executable, script, *sys.argv[1:]]
    )


def real_user() -> str:
    return os.environ.get("SUDO_USER") or getpass.getuser()


def real_home() -> Path:
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user:
        return Path("/home") / sudo_user
    return Path.home()
