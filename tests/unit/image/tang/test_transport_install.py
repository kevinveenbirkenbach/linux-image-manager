import hashlib
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from lim.core.errors import LimError
from lim.image.initramfs import transport
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.security.tang import config as tang_config

INITRAMFS_PHASES = ("init-top", "init-premount", "local-top", "local-premount", "init-bottom")
CLEVIS_PHASE = "local-top"
STAGING = "etc/lim/tang"
HOOKS_LINE = "HOOKS=(base udev netconf {extra}encryptssh filesystems)\n"
DIGEST_RUNNER = Path(__file__).parent / "fixtures" / "run" / "digest.sh"
WG_VALUES_RUNNER = Path(__file__).parent / "fixtures" / "run" / "wg_values.sh"
WG_UP_RUNNER = Path(__file__).parent / "fixtures" / "run" / "tunnel_up.sh"
FAKE_TOOLS = Path(__file__).parent / "fixtures" / "bin"


def _mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def _root(tmp_path, hooks):
    root = tmp_path / "root"
    (root / "etc").mkdir(parents=True)
    (root / "etc/mkinitcpio.conf").write_text(HOOKS_LINE.format(extra=hooks))
    return root


@pytest.fixture
def install(write_config, local_install):
    def run(backend, root, data):
        path = write_config(data, 0o600)
        backend.install_tang_transport(root, tang_config.load(path), path)
        return path

    run.calls = local_install
    return run


@pytest.fixture(params=[InitramfsToolsBackend, MkinitcpioBackend], ids=["tools", "mkinitcpio"])
def backend(request):
    return request.param()


@pytest.fixture(params=["wireguard_config", "tor_config"], ids=["wireguard", "tor"])
def any_config(request):
    return request.getfixturevalue(request.param)


class TestTransportConfigCopy:
    def test_copy_is_byte_for_byte_and_private(self, tmp_path, backend, any_config, install):
        root = _root(tmp_path, "dropbear ")
        path = install(backend, root, any_config)
        copy = root / STAGING / "transport-config"
        assert copy.read_bytes() == path.read_bytes()
        assert _mode(copy) == 0o600

    def test_digest_script_writes_the_sha256_of_the_copy(self, tmp_path):
        run_dir, lim_dir = tmp_path / "run", tmp_path / "etc"
        lim_dir.mkdir()
        payload = b'{"a": "\xc3\xa4\\r\\n"}\r\n \x00'
        (lim_dir / "transport-config").write_bytes(payload)
        library = transport.TANG_SOURCE_DIR / "transport.sh"
        subprocess.run(
            ["sh", str(DIGEST_RUNNER), str(library), str(lim_dir), str(run_dir)],
            check=True,
            capture_output=True,
        )
        written = (run_dir / "transport-config.sha256").read_text()
        assert written == hashlib.sha256(payload).hexdigest() + "\n"


class TestWireguard:
    def test_address_and_allowed_ips_split_with_sed_alone(self, tmp_path):
        lim_dir, tools = tmp_path / "etc", tmp_path / "bin"
        lim_dir.mkdir()
        tools.mkdir()
        (tools / "sed").symlink_to(shutil.which("sed"))
        (lim_dir / "wg0.conf").write_text(
            "[Interface]\nAddress = 10.8.0.2/24,fd00::2/64 # tunnel\n"
            "[Peer]\n  AllowedIPs=10.8.0.0/24, 192.0.2.7/32\n"
        )
        library = transport.TANG_SOURCE_DIR / "transport.sh"
        result = subprocess.run(
            [shutil.which("sh"), str(WG_VALUES_RUNNER), str(library), str(lim_dir)],
            check=True,
            capture_output=True,
            text=True,
            env={"PATH": str(tools)},
        )
        assert result.stdout.split() == ["10.8.0.2/24", "fd00::2/64", "10.8.0.0/24", "192.0.2.7/32"]

    def test_an_allowed_network_equal_to_the_address_prefix_comes_up(self, tmp_path):
        lim_dir, routes = tmp_path / "etc", tmp_path / "routes"
        lim_dir.mkdir()
        (lim_dir / "wg0.conf").write_text(
            "[Interface]\nAddress = 10.8.0.2/24\n[Peer]\nAllowedIPs = 10.8.0.0/24\n"
        )
        library = transport.TANG_SOURCE_DIR / "transport.sh"
        subprocess.run(
            [shutil.which("sh"), str(WG_UP_RUNNER), str(library), str(lim_dir), str(tmp_path)],
            check=True,
            capture_output=True,
            env={
                **os.environ,
                "PATH": f"{FAKE_TOOLS}:{os.environ['PATH']}",
                "FAKE_IP_ROUTES": str(routes),
            },
        )
        assert routes.read_text().split() == ["10.8.0.0/24"]

    def test_a_second_tunnel_setup_over_existing_routes_succeeds(self, tmp_path):
        lim_dir, routes = tmp_path / "etc", tmp_path / "routes"
        lim_dir.mkdir()
        (lim_dir / "wg0.conf").write_text(
            "[Interface]\nAddress = 10.8.0.2/24\n[Peer]\nAllowedIPs = 10.9.0.0/24, 192.0.2.7/32\n"
        )
        library = transport.TANG_SOURCE_DIR / "transport.sh"
        command = [shutil.which("sh"), str(WG_UP_RUNNER), str(library), str(lim_dir), str(tmp_path)]
        env = {
            **os.environ,
            "PATH": f"{FAKE_TOOLS}:{os.environ['PATH']}",
            "FAKE_IP_ROUTES": str(routes),
        }
        subprocess.run(command, check=True, capture_output=True, env=env)
        subprocess.run(command, check=True, capture_output=True, env=env)
        assert routes.read_text().split() == ["10.9.0.0/24", "192.0.2.7/32"]

    def test_interface_config_is_staged_privately(
        self, tmp_path, backend, wireguard_config, install
    ):
        root = _root(tmp_path, "dropbear ")
        install(backend, root, wireguard_config)
        interface = root / STAGING / "wg0.conf"
        assert interface.read_text() == wireguard_config["wireguard"]["config"]
        assert _mode(interface) == 0o600
        assert not (root / STAGING / "tor-client-torrc").exists()

    def test_initramfs_tools_runs_the_tunnel_before_clevis(
        self, tmp_path, wireguard_config, install
    ):
        root = tmp_path / "root"
        install(InitramfsToolsBackend(), root, wireguard_config)
        scripts = root / "etc/initramfs-tools/scripts"
        phase = next(p for p in INITRAMFS_PHASES if (scripts / p / "lim-tang-transport").is_file())
        assert INITRAMFS_PHASES.index(phase) < INITRAMFS_PHASES.index(CLEVIS_PHASE)
        assert _mode(scripts / phase / "lim-tang-transport") == 0o755
        assert _mode(root / "etc/initramfs-tools/hooks/lim-tang-transport") == 0o755

    def test_mkinitcpio_puts_the_hook_before_clevis_and_dropbear(
        self, tmp_path, wireguard_config, install
    ):
        root = _root(tmp_path, "dropbear clevis ")
        install(MkinitcpioBackend(), root, wireguard_config)
        hooks = (root / "etc/mkinitcpio.conf").read_text()
        assert "netconf lim-tang-transport dropbear clevis lim-tang-unlock encryptssh" in hooks
        assert _mode(root / "etc/initcpio/install/lim-tang-transport") == 0o644
        assert (root / "etc/initcpio/hooks/lim-tang-transport").is_file()

    def test_mkinitcpio_hook_goes_before_clevis_when_clevis_comes_first(
        self, tmp_path, wireguard_config, install
    ):
        root = _root(tmp_path, "clevis dropbear ")
        install(MkinitcpioBackend(), root, wireguard_config)
        hooks = (root / "etc/mkinitcpio.conf").read_text()
        assert "netconf lim-tang-transport clevis dropbear" in hooks

    def test_mkinitcpio_hook_is_not_added_twice(self, tmp_path, wireguard_config, install):
        root = _root(tmp_path, "dropbear ")
        install(MkinitcpioBackend(), root, wireguard_config)
        install(MkinitcpioBackend(), root, wireguard_config)
        hooks = (root / "etc/mkinitcpio.conf").read_text()
        assert hooks.count("lim-tang-transport") == 1
        assert hooks.count("lim-tang-unlock") == 1


class TestTor:
    def test_client_config_authorization_and_socks5h_are_staged(
        self, tmp_path, backend, tor_config, install
    ):
        root = _root(tmp_path, "dropbear ")
        install(backend, root, tor_config)
        label = tor_config["tor"]["onion"].removesuffix(".onion")
        authorization = root / STAGING / "tor-auth" / f"{label}.auth_private"
        assert authorization.read_text() == f"{label}:descriptor:x25519:KEY\n"
        assert _mode(authorization) == 0o600
        proxy = (root / STAGING / "proxy.env").read_text()
        assert re.fullmatch(r"ALL_PROXY=socks5h://127\.0\.0\.1:\d+\n", proxy)
        assert (root / STAGING / "tor-client-torrc").is_file()
        assert not (root / STAGING / "wg0.conf").exists()

    def test_proxy_port_is_the_socks_port_of_the_client_torrc(self):
        torrc = (transport.TANG_SOURCE_DIR / "torrc-client").read_text()
        settings = dict(line.split(maxsplit=1) for line in torrc.splitlines())
        proxy = (transport.TANG_SOURCE_DIR / "proxy.env").read_text()
        address = urlsplit(proxy.strip().partition("=")[2])
        assert f"{address.hostname}:{address.port}" == settings["SocksPort"]

    def test_hostile_onion_name_writes_nothing(self, tmp_path, backend, tor_config, install):
        tor_config["tor"]["onion"] = "../../evil.onion"
        root = _root(tmp_path, "dropbear ")
        with pytest.raises(LimError, match=r"not a valid \.onion name"):
            install(backend, root, tor_config)
        assert install.calls == []


class TestShippedFiles:
    def test_every_placed_source_exists(self, tmp_path, backend, any_config, install):
        root = _root(tmp_path, "dropbear ")
        install(backend, root, any_config)
        assert install.calls
        assert all(target.is_file() for target in install.calls)
