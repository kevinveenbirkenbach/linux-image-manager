import contextlib
import shutil
import socket
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.e2e.qemu import _config as qemu_config
from tests.e2e.qemu import _harness, _timing
from tests.e2e.qemu._config import QemuSpec
from tests.e2e.qemu._harness import HarnessConfig, TorNet
from tests.e2e.qemu.tang import _guest, _onion, _server, _transport

REPO_ROOT = Path(__file__).resolve().parents[3]
_REQUIRED = [
    qemu_config.qemu_binary("x86_64"),
    "debootstrap",
    "cryptsetup",
    "tor",
    "sfdisk",
    "mkfs.vfat",
    "losetup",
    "udevadm",
    "ssh",
    "ssh-keygen",
    "wg",
    "ip",
    "openssl",
]
_MISSING = [tool for tool in _REQUIRED if shutil.which(tool) is None] + [
    str(path) for path in (_server.TANGD, _server.TANGD_KEYGEN) if not path.is_file()
]

pytestmark = [
    pytest.mark.e2e_vm,
    pytest.mark.e2e_net,
    pytest.mark.skipif(bool(_MISSING), reason=f"QEMU Tang unlock needs: {', '.join(_MISSING)}"),
]

HOLD_RETRIES = 4
LATE_SECONDS = 60
TAMPERED_FILE = "config.txt"


@dataclass(frozen=True)
class TangGuest:
    spec: QemuSpec
    front: _server.TangFront
    config_digest: str


def _harness_config(work_dir: Path) -> HarnessConfig:
    return HarnessConfig(
        repo_root=REPO_ROOT,
        work_dir=work_dir,
        os_family="debian",
        unlock_transport="direct",
        partitioned=True,
    )


@contextlib.contextmanager
def _tang(work_dir: Path) -> Iterator[tuple[_server.TangFront, Path]]:
    database = work_dir / "tang-db"
    _server.create_database(database)
    backend = _server.tangd_backend(database)
    adv = work_dir / "tang-adv.json"
    _server.export_advertisement(backend, adv)
    yield _server.TangFront(backend, "serve"), adv


def _build_and_bind(
    cfg: HarnessConfig, ssh_key: Path, net: TorNet, binding: _guest.Binding
) -> QemuSpec:
    built = _harness.build(cfg, ssh_key, net)
    _guest.prepare(built)
    return _guest.bind(built, binding)


@pytest.fixture(scope="module")
def wireguard_guest(tmp_path_factory) -> Iterator[TangGuest]:
    cfg = _harness_config(tmp_path_factory.mktemp("qemu-tang-wireguard"))
    host, peer = _transport.wireguard_keys(), _transport.wireguard_keys()
    udp_port = _transport.free_port(socket.SOCK_DGRAM)
    tang_port = _transport.free_port(socket.SOCK_STREAM)
    with (
        _harness.prepared(cfg) as (ssh_key, net),
        _transport.wireguard_tunnel(cfg.work_dir, udp_port, host, peer.public) as address,
        _tang(cfg.work_dir) as (front, adv),
        _server.listen_tcp(front, address, tang_port),
    ):
        config = cfg.work_dir / "tang-transport.json"
        wg_config = _transport.guest_wireguard_config(peer, host.public, udp_port)
        digest = _transport.write_config(config, "wireguard", {"config": wg_config})
        url = f"http://{address}:{tang_port}"
        binding = _guest.Binding(url, "wireguard", config, adv, _transport.unanswered_relay_url())
        yield TangGuest(_build_and_bind(cfg, ssh_key, net, binding), front, digest)


@pytest.fixture(scope="module")
def tor_guest(tmp_path_factory) -> Iterator[TangGuest]:
    cfg = _harness_config(tmp_path_factory.mktemp("qemu-tang-tor"))
    socket_path = cfg.work_dir / "tang.sock"
    with (
        _harness.prepared(cfg) as (ssh_key, net),
        _tang(cfg.work_dir) as (front, adv),
        _server.listen_unix(front, socket_path),
        _onion.onion_service(cfg.work_dir, socket_path) as service,
    ):
        config = cfg.work_dir / "tang-transport.json"
        section = {"onion": service.address, "client_auth_key": service.client_auth_key}
        digest = _transport.write_config(config, "tor", section)
        url = f"http://{service.address}"
        binding = _guest.Binding(url, "tor", config, adv, _transport.unanswered_relay_url())
        yield TangGuest(_build_and_bind(cfg, ssh_key, net, binding), front, digest)


def _reports(tang_guest: TangGuest, kind: str) -> list[_guest.Report]:
    return [report for report in _guest.watcher_reports(tang_guest.spec) if report.kind == kind]


def _assert_unlocked_by_tang(tang_guest: TangGuest) -> None:
    assert not _guest.delivered(tang_guest.spec)
    assert tang_guest.front.counts["recovered"] >= 1
    confirmed = [r.payload["transport_config_sha256"] for r in _reports(tang_guest, "confirm")]
    assert confirmed == [tang_guest.config_digest]


def test_guest_unlocks_from_tang_over_wireguard(wireguard_guest):
    wireguard_guest.front.restart("serve")
    _guest.boot_by_tang(wireguard_guest.spec, "direct")
    _assert_unlocked_by_tang(wireguard_guest)


def test_stalled_tang_falls_back_to_the_dropbear_prompt(wireguard_guest):
    wireguard_guest.front.restart("stall")
    _guest.boot_by_passphrase_after(wireguard_guest.spec, 2 * _transport.RETRY_SECONDS)
    assert _guest.delivered(wireguard_guest.spec)
    assert wireguard_guest.front.counts["stall"] >= 1
    assert wireguard_guest.front.counts["recovered"] == 0


def test_late_tang_unlocks_through_the_retry(wireguard_guest):
    wireguard_guest.front.restart("drop")
    wireguard_guest.front.open_after_contact(LATE_SECONDS)
    _guest.boot_by_tang(wireguard_guest.spec, "direct")
    assert wireguard_guest.front.counts["drop"] >= 1
    _assert_unlocked_by_tang(wireguard_guest)


def test_refusing_tang_leaves_the_guest_locked(wireguard_guest):
    wireguard_guest.front.restart("refuse")
    budget = _timing.boot_budget(wireguard_guest.spec.accel, "direct")
    hold = HOLD_RETRIES * _transport.RETRY_SECONDS + budget.initial_delivery_delay
    _guest.boot_by_passphrase_after(wireguard_guest.spec, hold)
    assert _guest.delivered(wireguard_guest.spec)
    assert wireguard_guest.front.counts["refused"] >= 1
    assert wireguard_guest.front.counts["recovered"] == 0


def test_changed_boot_file_reaches_the_watcher(wireguard_guest):
    wireguard_guest.front.restart("serve")
    changed = _guest.tamper(wireguard_guest.spec, TAMPERED_FILE)
    _guest.boot_by_tang(wireguard_guest.spec, "direct")
    tampered = _reports(wireguard_guest, "tamper")
    assert [[Path(path).name for path in r.payload["paths"]] for r in tampered] == [[changed]]


def test_guest_unlocks_from_tang_over_tor_without_a_direct_route(tor_guest):
    tor_guest.front.restart("serve")
    _guest.boot_by_tang(tor_guest.spec, "tor")
    _assert_unlocked_by_tang(tor_guest)
