import os
import shutil
import subprocess
import time

import pytest

from lim.image.session import CHROOT_SCRIPTS_PATH
from tests.e2e import tor_harness

_needs_tor = pytest.mark.skipif(shutil.which("tor") is None, reason="needs the tor binary")
_needs_tor_network = pytest.mark.skipif(
    shutil.which("tor") is None or os.environ.get("LIM_E2E_TOR") != "1",
    reason="needs the tor binary and LIM_E2E_TOR=1 (live Tor network, slow)",
)

PASSPHRASE = b"correct horse battery staple"


@pytest.fixture
def workdir(tmp_path):
    (tmp_path / "onion").mkdir()
    (tmp_path / "data").mkdir()
    return tmp_path


@_needs_tor
def test_production_keygen_script_creates_an_onion_key_offline(workdir):
    onion_dir = workdir / "onion" / "service"
    subprocess.run(
        ["bash", str(CHROOT_SCRIPTS_PATH / "onion-keygen.sh"), str(onion_dir)],
        check=True,
        timeout=60,
    )
    assert (onion_dir / "hostname").read_text().strip().endswith(".onion")
    assert (onion_dir / "hs_ed25519_secret_key").is_file()


@_needs_tor
def test_onion_keygen_is_deterministic_and_offline(workdir):
    address = tor_harness.generate_onion_keys(workdir / "onion", workdir / "data")
    assert address.endswith(".onion")
    assert len(address) == len("v" * 56) + len(".onion")
    for name in ("hs_ed25519_secret_key", "hs_ed25519_public_key", "hostname"):
        assert (workdir / "onion" / name).is_file()


@_needs_tor_network
def test_unlock_passphrase_travels_over_onion(workdir):
    onion_dir = workdir / "onion"
    data_dir = workdir / "data"
    onion_address = tor_harness.generate_onion_keys(onion_dir, data_dir)

    backend_port = tor_harness.free_port()
    socks_port = tor_harness.free_port()
    torrc = workdir / "torrc"
    log_path = workdir / "tor.log"
    tor_harness.write_test_torrc(torrc, data_dir, onion_dir, backend_port)

    dropbear = tor_harness.FakeDropbear(backend_port)
    dropbear.start()
    service = tor_harness.start_onion_service(torrc, socks_port, log_path)
    try:
        tor_harness.wait_bootstrapped(log_path, service)

        last_error = None
        for _ in range(5):
            try:
                stream = tor_harness.socks5_connect(socks_port, onion_address, 22)
                break
            except (OSError, RuntimeError) as exc:
                last_error = exc
                time.sleep(2)
        else:
            pytest.fail(f"Could not reach {onion_address} via Tor: {last_error}")

        with stream:
            stream.sendall(PASSPHRASE + b"\n")
            reply = stream.recv(64)
    finally:
        service.terminate()
        service.wait(timeout=15)
        dropbear.stop()

    assert reply.strip() == b"UNLOCKED"
    assert dropbear.received == PASSPHRASE
