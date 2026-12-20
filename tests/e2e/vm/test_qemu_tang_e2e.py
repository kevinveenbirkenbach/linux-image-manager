import contextlib
import shutil
import socket
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.e2e.qemu import config as qemu_config
from tests.e2e.qemu import harness, timing
from tests.e2e.qemu.config import QemuSpec
from tests.e2e.qemu.harness import HarnessConfig, TorNet
from tests.e2e.qemu.tang import guest, onion, server, transport

REPO_ROOT = Path(__file__).resolve().parents[3]
_REQUIRED = [
    qemu_config.qemu_binary("x86_64"),
    "debootstrap",
    "cryptsetup",
    "tor",
    "sfdisk",
    "mkfs.vfat",
    "losetup",
    "ssh",
    "ssh-keygen",
    "wg",
    "ip",
    "openssl",
]
_MISSING = [tool for tool in _REQUIRED if shutil.which(tool) is None] + [
    str(path) for path in (server.TANGD, server.TANGD_KEYGEN) if not path.is_file()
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
    front: server.TangFront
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
def _tang(work_dir: Path) -> Iterator[tuple[server.TangFront, Path]]:
    database = work_dir / "tang-db"
    server.create_database(database)
    backend = server.tangd_backend(database)
    adv = work_dir / "tang-adv.json"
    server.export_advertisement(backend, adv)
    yield server.TangFront(backend, "serve"), adv


def _build_and_bind(
    cfg: HarnessConfig, ssh_key: Path, net: TorNet, binding: guest.Binding
) -> QemuSpec:
    built = harness.build(cfg, ssh_key, net)
    guest.prepare(built)
    return guest.bind(built, binding)


@pytest.fixture(scope="module")
def wireguard_guest(tmp_path_factory) -> Iterator[TangGuest]:
    cfg = _harness_config(tmp_path_factory.mktemp("qemu-tang-wireguard"))
    host, peer = transport.wireguard_keys(), transport.wireguard_keys()
    udp_port = transport.free_port(socket.SOCK_DGRAM)
    tang_port = transport.free_port(socket.SOCK_STREAM)
    with (
        harness.prepared(cfg) as (ssh_key, net),
        transport.wireguard_tunnel(cfg.work_dir, udp_port, host, peer.public) as address,
        _tang(cfg.work_dir) as (front, adv),
        server.listen_tcp(front, address, tang_port),
    ):
        config = cfg.work_dir / "tang-transport.json"
        wg_config = transport.guest_wireguard_config(peer, host.public, udp_port)
        digest = transport.write_config(config, "wireguard", {"config": wg_config})
        url = f"http://{address}:{tang_port}"
        binding = guest.Binding(url, "wireguard", config, adv, transport.unanswered_relay_url())
        yield TangGuest(_build_and_bind(cfg, ssh_key, net, binding), front, digest)


@pytest.fixture(scope="module")
def tor_guest(tmp_path_factory) -> Iterator[TangGuest]:
    cfg = _harness_config(tmp_path_factory.mktemp("qemu-tang-tor"))
    socket_path = cfg.work_dir / "tang.sock"
    with (
        harness.prepared(cfg) as (ssh_key, net),
        _tang(cfg.work_dir) as (front, adv),
        server.listen_unix(front, socket_path),
        onion.onion_service(cfg.work_dir, socket_path) as service,
    ):
        config = cfg.work_dir / "tang-transport.json"
        section = {"onion": service.address, "client_auth_key": service.client_auth_key}
        digest = transport.write_config(config, "tor", section)
        url = f"http://{service.address}"
        binding = guest.Binding(url, "tor", config, adv, transport.unanswered_relay_url())
        yield TangGuest(_build_and_bind(cfg, ssh_key, net, binding), front, digest)


def _reports(tang_guest: TangGuest, kind: str) -> list[guest.Report]:
    return [report for report in guest.watcher_reports(tang_guest.spec) if report.kind == kind]


def _assert_unlocked_by_tang(tang_guest: TangGuest) -> None:
    assert not guest.delivered(tang_guest.spec)
    assert tang_guest.front.counts["recovered"] >= 1
    confirmed = [r.payload["transport_config_sha256"] for r in _reports(tang_guest, "confirm")]
    assert confirmed == [tang_guest.config_digest]


def test_guest_unlocks_from_tang_over_wireguard(wireguard_guest):
    wireguard_guest.front.restart("serve")
    guest.boot_by_tang(wireguard_guest.spec, "direct")
    _assert_unlocked_by_tang(wireguard_guest)


def test_stalled_tang_falls_back_to_the_dropbear_prompt(wireguard_guest):
    wireguard_guest.front.restart("stall")
    guest.boot_by_passphrase_after(wireguard_guest.spec, 2 * transport.RETRY_SECONDS)
    assert guest.delivered(wireguard_guest.spec)
    assert wireguard_guest.front.counts["stall"] >= 1
    assert wireguard_guest.front.counts["recovered"] == 0


def test_late_tang_unlocks_through_the_retry(wireguard_guest):
    wireguard_guest.front.restart("drop")
    wireguard_guest.front.open_after_contact(LATE_SECONDS)
    guest.boot_by_tang(wireguard_guest.spec, "direct")
    assert wireguard_guest.front.counts["drop"] >= 1
    _assert_unlocked_by_tang(wireguard_guest)


def test_refusing_tang_leaves_the_guest_locked(wireguard_guest):
    wireguard_guest.front.restart("refuse")
    budget = timing.boot_budget(wireguard_guest.spec.accel, "direct")
    hold = HOLD_RETRIES * transport.RETRY_SECONDS + budget.initial_delivery_delay
    guest.boot_by_passphrase_after(wireguard_guest.spec, hold)
    assert guest.delivered(wireguard_guest.spec)
    assert wireguard_guest.front.counts["refused"] >= 1
    assert wireguard_guest.front.counts["recovered"] == 0


def test_changed_boot_file_reaches_the_watcher(wireguard_guest):
    wireguard_guest.front.restart("serve")
    guest.tamper(wireguard_guest.spec, TAMPERED_FILE)
    guest.boot_by_tang(wireguard_guest.spec, "direct")
    tampered = _reports(wireguard_guest, "tamper")
    assert [[Path(path).name for path in r.payload["paths"]] for r in tampered] == [[TAMPERED_FILE]]


def test_guest_unlocks_from_tang_over_tor_without_a_direct_route(tor_guest):
    tor_guest.front.restart("serve")
    guest.boot_by_tang(tor_guest.spec, "tor")
    _assert_unlocked_by_tang(tor_guest)
