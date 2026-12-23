import subprocess

import pytest

from lim.image.initramfs.update import remote_target
from lim.image.initramfs.update.remote_target import Connection

pytestmark = pytest.mark.e2e


def _settings(tmp_path, own_config):
    config = tmp_path / "config"
    config.write_text(own_config)
    connection = Connection("pi", "pi.lan", "op", tmp_path / "known_hosts", [])
    ssh, *rest = remote_target.ssh_argv(connection, ["true"], tty=True)
    shown = subprocess.run(
        [ssh, "-G", "-F", str(config), *rest], capture_output=True, text=True, check=True
    ).stdout
    return dict(line.split(" ", 1) for line in shown.splitlines())


def test_a_connection_that_falls_silent_ends_by_itself(tmp_path):
    assert int(_settings(tmp_path, "")["serveraliveinterval"]) > 0


def test_ssh_never_rewrites_the_pins_that_a_run_compares(tmp_path):
    assert _settings(tmp_path, "UpdateHostKeys yes\n")["updatehostkeys"] == "false"
