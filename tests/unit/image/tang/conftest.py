import json

import pytest

WG_TEXT = (
    "[Interface]\n"
    "PrivateKey = AAAA\n"
    "Address = 10.8.0.2/32\n"
    "\n"
    "[Peer]\n"
    "PublicKey = BBBB\n"
    "Endpoint = vpn.example.org:51820\n"
    "AllowedIPs = 10.8.0.1/32, 192.168.7.0/24  # tang and lan\n"
)
ONION = "abcdefghijklmnop.onion"


@pytest.fixture
def wireguard_config():
    return {
        "version": 1,
        "transport": "wireguard",
        "wireguard": {"config": WG_TEXT},
        "relay_address": "192.168.7.9",
        "window_minutes": 10,
        "grace_minutes": 5,
        "retry_seconds": 60,
    }


@pytest.fixture
def tor_config():
    return {
        "version": 1,
        "transport": "tor",
        "tor": {"onion": ONION, "client_auth_key": "descriptor:x25519:KEY"},
        "relay_address": "192.168.7.9",
        "window_minutes": 10,
        "grace_minutes": 5,
        "retry_seconds": 60,
    }


@pytest.fixture
def write_config(tmp_path):
    def write(data, mode):
        path = tmp_path / "transport.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        path.chmod(mode)
        return path

    return write


@pytest.fixture
def adv_file(tmp_path):
    path = tmp_path / "adv.jws"
    path.write_text("{}", encoding="utf-8")
    return path
