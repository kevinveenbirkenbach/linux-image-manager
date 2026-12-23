import contextlib
import json
import os
import socket
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from lim.image.initramfs import transport
from tests.unit.image.tang.conftest import ONION

RUNNERS = Path(__file__).parent / "fixtures" / "run"
FAKE_TOOLS = Path(__file__).parent / "fixtures" / "bin"
LIBRARY = transport.TANG_SOURCE_DIR / "unlock.sh"
NEVER = 99


@pytest.fixture
def lim_dir(tmp_path):
    directory = tmp_path / "etc"
    directory.mkdir()
    (directory / "tang-unlock-target").write_text("uuid-a 2 rootmap\n")
    return directory


def _retry(tmp_path, lim_dir, tang_at, passphrase_at):
    mapper, counter = tmp_path / "mapper", tmp_path / "count"
    mapper.mkdir()
    counter.write_text("0\n")
    arguments = [str(lim_dir), str(mapper), str(counter), str(tang_at), str(passphrase_at)]
    subprocess.run(
        ["sh", str(RUNNERS / "retry.sh"), str(LIBRARY), *arguments],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return int(counter.read_text())


def _call(lim_dir, run_dir, *command):
    return subprocess.run(
        ["sh", str(RUNNERS / "unlock.sh"), str(LIBRARY), str(lim_dir), str(run_dir), *command],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout


class TestRetry:
    def test_retries_until_tang_answers(self, tmp_path, lim_dir):
        assert _retry(tmp_path, lim_dir, 3, NEVER) == 3

    def test_a_passphrase_unlock_ends_the_retry(self, tmp_path, lim_dir):
        assert _retry(tmp_path, lim_dir, NEVER, 2) == 2


class TestStagedConfig:
    def test_interval_comes_from_the_staged_transport_config(
        self, tmp_path, lim_dir, wireguard_config
    ):
        (lim_dir / "transport-config").write_text(json.dumps(wireguard_config))
        seconds = _call(
            lim_dir, tmp_path, "lim_tang_retry_seconds", str(lim_dir / "transport-config")
        )
        assert seconds.strip() == str(wireguard_config["retry_seconds"])

    def test_tor_fetch_goes_through_socks5h(self, tmp_path, lim_dir):
        proxy = _call(
            lim_dir, tmp_path, "lim_tang_proxy", str(transport.TANG_SOURCE_DIR / "proxy.env")
        )
        assert proxy.startswith("socks5h://127.0.0.1:")
        assert _call(lim_dir, tmp_path, "lim_tang_proxy", str(tmp_path / "absent.env")) == ""

    def test_the_retry_runs_beside_the_prompt_until_stopped(
        self, tmp_path, lim_dir, wireguard_config
    ):
        (lim_dir / "transport-config").write_text(json.dumps(wireguard_config))
        run_dir = tmp_path / "run"
        command = ["sh", str(RUNNERS / "unlock.sh"), str(LIBRARY), str(lim_dir), str(run_dir)]
        subprocess.run(
            [*command, "lim_tang_unlock_start", "false"],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
        )
        pid = int((run_dir / "tang-unlock.pid").read_text())
        os.kill(pid, 0)
        _call(lim_dir, run_dir, "lim_tang_unlock_stop")
        assert not (run_dir / "tang-unlock.pid").exists()

    def test_an_open_by_tang_ends_the_encryptssh_prompt(self, tmp_path, lim_dir, wireguard_config):
        (lim_dir / "transport-config").write_text(json.dumps(wireguard_config))
        done = tmp_path / ".done"
        subprocess.run(
            ["sh", str(RUNNERS / "deliver_open.sh"), str(LIBRARY), str(lim_dir), str(done)],
            check=True,
            capture_output=True,
            timeout=30,
            env={**os.environ, "PATH": f"{FAKE_TOOLS}{os.pathsep}{os.environ['PATH']}"},
        )
        assert done.is_file()

    def test_without_a_binding_no_retry_starts(self, tmp_path):
        run_dir = tmp_path / "run"
        _call(tmp_path, run_dir, "lim_tang_unlock_start", "false")
        assert not (run_dir / "tang-unlock.pid").exists()


class Relay(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.asked.append(self.path)
        self.send_response(200)
        self.end_headers()

    def log_message(self, *_args):
        return


@pytest.fixture
def relay():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Relay)
    server.asked = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def proxy():
    listener = socket.create_server(("127.0.0.1", 0))
    connections = []

    def accept():
        with contextlib.suppress(OSError):
            while True:
                connections.append(listener.accept()[0])
                connections[-1].close()

    waiting = threading.Thread(target=accept, daemon=True)
    waiting.start()
    yield listener.getsockname()[1], connections
    listener.shutdown(socket.SHUT_RDWR)
    waiting.join(timeout=5)
    listener.close()
    assert not waiting.is_alive()


def test_the_relay_is_asked_on_the_lan_and_tang_through_the_proxy(
    tmp_path, lim_dir, tor_config, relay, proxy
):
    port, connections = proxy
    config = {**tor_config, "relay_address": "127.0.0.1"}
    (lim_dir / "transport-config").write_text(json.dumps(config, indent=2))
    (lim_dir / "proxy.env").write_text(f"ALL_PROXY=socks5h://127.0.0.1:{port}\n")
    urls = [f"http://127.0.0.1:{relay.server_address[1]}/rec/kid", f"http://{ONION}/rec/kid"]
    subprocess.run(
        ["sh", str(RUNNERS / "relay_fetch.sh"), str(LIBRARY), str(lim_dir), str(tmp_path), *urls],
        check=True,
        capture_output=True,
        timeout=30,
        env={"PATH": os.environ["PATH"]},
    )
    assert relay.asked == ["/rec/kid"]
    assert len(connections) == 1
