import shutil
import subprocess
import time

import pytest

from lim.image.session import CHROOT_SCRIPTS_PATH
from tests.e2e import _tor_harness
from tests.e2e.qemu.boot import _endpoint

pytestmark = pytest.mark.skipif(shutil.which("tor") is None, reason="needs the tor binary")

PASSPHRASE = b"correct horse battery staple"
ONION_RETRY_INTERVAL = 5


@pytest.fixture
def workdir(tmp_path):
    (tmp_path / "onion").mkdir()
    (tmp_path / "data").mkdir()
    return tmp_path


@pytest.mark.e2e
def test_production_keygen_script_creates_an_onion_key_offline(workdir):
    onion_dir = workdir / "onion" / "service"
    subprocess.run(
        ["bash", str(CHROOT_SCRIPTS_PATH / "onion-keygen.sh"), str(onion_dir)],
        check=True,
        timeout=60,
    )
    assert (onion_dir / "hostname").read_text().strip().endswith(".onion")
    assert (onion_dir / "hs_ed25519_secret_key").is_file()


@pytest.mark.e2e
def test_onion_keygen_is_deterministic_and_offline(workdir):
    address = _tor_harness.generate_onion_keys(workdir / "onion", workdir / "data")
    assert address.endswith(".onion")
    assert len(address) == len("v" * 56) + len(".onion")
    for name in ("hs_ed25519_secret_key", "hs_ed25519_public_key", "hostname"):
        assert (workdir / "onion" / name).is_file()


@pytest.mark.e2e_net
def test_unlock_passphrase_travels_over_onion(workdir):
    onion_dir = workdir / "onion"
    data_dir = workdir / "data"
    onion_address = _tor_harness.generate_onion_keys(onion_dir, data_dir)

    backend_port = _tor_harness.free_port()
    socks_port = _tor_harness.free_port()
    torrc = workdir / "torrc"
    control_socket = workdir / "control"
    log_path = workdir / "tor.log"
    _tor_harness.write_test_torrc(torrc, data_dir, onion_dir, backend_port)

    dropbear = _tor_harness.FakeDropbear(backend_port)
    dropbear.start()
    service = _tor_harness.start_onion_service(torrc, socks_port, control_socket, log_path)
    try:
        _tor_harness.wait_bootstrapped(log_path, service)

        deadline = time.monotonic() + _tor_harness.ONION_PUBLISH_TIMEOUT
        while True:
            try:
                _endpoint.forget_failed_lookups(control_socket)
                stream = _tor_harness.socks5_connect(
                    socks_port, onion_address, 22, _tor_harness.ONION_CONNECT_TIMEOUT
                )
                break
            except (OSError, RuntimeError) as exc:
                if deadline - time.monotonic() <= ONION_RETRY_INTERVAL:
                    log = log_path.read_text()
                    pytest.fail(f"Could not reach {onion_address} via Tor: {exc}\n{log}")
                time.sleep(ONION_RETRY_INTERVAL)

        with stream:
            stream.sendall(PASSPHRASE + b"\n")
            reply = stream.recv(64)
    finally:
        service.terminate()
        service.wait(timeout=15)
        dropbear.stop()

    assert reply.strip() == b"UNLOCKED"
    assert dropbear.received == PASSPHRASE
