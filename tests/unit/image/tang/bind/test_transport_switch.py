import subprocess
from pathlib import Path

import pytest

from lim.image.initramfs import transport
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.security.tang import config as tang_config
from tests.unit.image.tang.conftest import ONION

WHICH_TRANSPORT = Path(__file__).parents[1] / "fixtures" / "run" / "which_transport.sh"
NEW_ONION = "ponmlkjihgfedcba.onion"


@pytest.fixture(params=[InitramfsToolsBackend, MkinitcpioBackend], ids=["tools", "mkinitcpio"])
def switched(request, tmp_path, write_config, local_install):
    backend, root = request.param(), tmp_path / "root"
    (root / "etc").mkdir(parents=True)
    (root / "etc/mkinitcpio.conf").write_text("HOOKS=(base netconf dropbear encryptssh)\n")

    def run(*configs):
        for config in configs:
            path = write_config(config, 0o600)
            backend.install_tang_transport(root, tang_config.load(path), path)
        assert local_install
        return root / transport.STAGING_DIR

    return run


def _started(staging):
    library = transport.TANG_SOURCE_DIR / "transport.sh"
    command = ["sh", str(WHICH_TRANSPORT), str(library), str(staging)]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()


def test_a_switch_to_tor_starts_tor_and_drops_the_wireguard_key(
    switched, wireguard_config, tor_config
):
    staging = switched(wireguard_config, tor_config)
    assert _started(staging) == "tor"
    assert not (staging / "wg0.conf").exists()


def test_a_switch_to_wireguard_leaves_no_proxy_and_no_onion_key(
    switched, wireguard_config, tor_config
):
    staging = switched(tor_config, wireguard_config)
    assert _started(staging) == "wireguard"
    assert not (staging / "proxy.env").exists()
    assert not (staging / "tor-auth").exists()


def test_a_new_onion_address_drops_the_key_of_the_old_one(switched, tor_config):
    renewed = {**tor_config, "tor": {**tor_config["tor"], "onion": NEW_ONION}}
    keys = switched(tor_config, renewed) / "tor-auth"
    assert ONION != NEW_ONION
    assert [path.stem for path in keys.iterdir()] == [NEW_ONION.removesuffix(".onion")]
