import contextlib
import logging
import os
import platform
import socket
import subprocess
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from lim.image.initramfs import get_backend
from lim.image.security import hostkeys
from tests.e2e.qemu import _builder, _config, _timing, _tor_net
from tests.e2e.qemu._config import QemuSpec
from tests.e2e.qemu.boot import _unlock as boot_unlock

IMAGE_ENV_NAME = "image.env"
_SUDO_REFRESH_INTERVAL = 60
_logger = logging.getLogger(__name__)

THROWAWAY_UNLOCK_PHRASE = "lim-e2e-luks-passphrase"
DEFAULT_ARCH = "x86_64"
DEFAULT_SOCKS_PORT = 9052


@dataclass
class HarnessConfig:
    repo_root: Path
    work_dir: Path
    arch: str = DEFAULT_ARCH
    passphrase: str = THROWAWAY_UNLOCK_PHRASE
    chutney_path: Path | None = None
    chutney_network: str = "networks/basic"
    os_family: str = "arch"
    unlock_transport: str = "direct"
    builder: str = "host"
    partitioned: bool = False
    stale_torrc: bool = False
    system_ssh_user: str = ""


class _NullNet:
    socks_port = 0
    control_socket: Path | None = None
    test_network_conf: Path | None = None

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass


TorNet = _NullNet | _tor_net.PublicTorClient | _tor_net.ChutneyNetwork


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


_BUILD_SCRIPT = {
    "arch": "scripts/arch.sh",
    "debian": "scripts/debian.sh",
    "plain": "scripts/data-disks.sh",
}
_UNLOCK_COMMAND = {"arch": "", "debian": "cryptroot-unlock", "plain": ""}
_PIN_DISTRIBUTION = {"arch": "arch", "debian": "raspios", "plain": "arch"}


def choose_accel(arch: str) -> str:
    native = not _config.is_foreign(arch, platform.machine())
    if native and os.access("/dev/kvm", os.R_OK | os.W_OK):
        return "kvm"
    return "tcg"


def _generate_ssh_key(work_dir: Path) -> Path:
    key_path = work_dir / "unlock_key"
    subprocess.run(
        ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(key_path), "-q"],
        check=True,
    )
    return key_path


class _SudoKeepalive:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self) -> None:
        while not self._stop.wait(_SUDO_REFRESH_INTERVAL):
            subprocess.run(["sudo", "-n", "-v"], check=False)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)


def _acquire_sudo() -> _SudoKeepalive | None:
    if os.geteuid() == 0:
        return None
    print("\n[harness] The build stage needs root; enter your sudo password now.")
    subprocess.run(["sudo", "-v"], check=True)
    keepalive = _SudoKeepalive()
    keepalive.start()
    return keepalive


def build_argv(cfg: HarnessConfig, env_names: list[str]) -> list[str]:
    qemu_dir = cfg.repo_root / "tests/e2e/qemu"
    if cfg.builder == "container":
        return _builder.container_build_argv(
            qemu_dir / _builder.CONTAINER_ENTRY,
            env_names,
            cfg.work_dir,
            cfg.repo_root,
            _builder.ARCH_CONTAINER_IMAGE,
        )
    script = qemu_dir / _BUILD_SCRIPT[cfg.os_family]
    return _builder.host_build_argv(script, env_names, as_root=os.geteuid() == 0)


def _build_image(cfg: HarnessConfig, ssh_key: Path, test_network_conf: Path | None) -> None:
    build_env = {
        "WORK_DIR": str(cfg.work_dir),
        "REPO_ROOT": str(cfg.repo_root),
        "ARCH": cfg.arch,
        "PASSPHRASE": cfg.passphrase,
        "SSH_PUBKEY": f"{ssh_key}.pub",
        "PARTITIONED": str(int(cfg.partitioned)),
        "STALE_TORRC": str(int(cfg.stale_torrc)),
        "SYSTEM_SSH_USER": cfg.system_ssh_user,
    }
    if test_network_conf is not None:
        build_env["TOR_TEST_NETWORK_CONF"] = str(test_network_conf)
    subprocess.run(
        build_argv(cfg, list(build_env)),
        env={**os.environ, **build_env},
        check=True,
    )
    _reclaim_work_dir(cfg, required=True)


def _reclaim_work_dir(cfg: HarnessConfig, *, required: bool) -> None:
    if os.geteuid() == 0 or not cfg.work_dir.exists():
        return
    subprocess.run(
        ["sudo", "-n", "chown", "-R", str(os.getuid()), str(cfg.work_dir)],
        check=required,
    )


def _pin_host_keys(cfg: HarnessConfig) -> None:
    distribution = _PIN_DISTRIBUTION[cfg.os_family]
    keys = get_backend(distribution).host_public_keys(cfg.work_dir / "rootfs")
    if not keys:
        raise RuntimeError("lim found no initramfs host key in the built rootfs.")
    known_hosts = cfg.work_dir / "known_hosts"
    known_hosts.write_text(hostkeys.replace_known_hosts("", _config.HOST_KEY_ALIAS, keys))


def _make_tor_net(cfg: HarnessConfig):
    if cfg.unlock_transport == "direct":
        return _NullNet()
    if cfg.chutney_path is not None:
        return _tor_net.ChutneyNetwork(cfg.chutney_path, cfg.work_dir, cfg.chutney_network)
    return _tor_net.PublicTorClient(cfg.work_dir, DEFAULT_SOCKS_PORT)


def _load_spec(cfg: HarnessConfig, ssh_key: Path, net: TorNet) -> QemuSpec:
    env = boot_unlock.parse_env_file(cfg.work_dir / IMAGE_ENV_NAME)
    return QemuSpec(
        arch=cfg.arch,
        work_dir=cfg.work_dir,
        image_path=Path(env["IMAGE"]),
        kernel_path=Path(env["KERNEL"]),
        initramfs_path=Path(env["INITRAMFS"]),
        luks_uuid=env["LUKS_UUID"],
        mapper_name=env["MAPPER_NAME"],
        onion_address=env["ONION_ADDRESS"],
        passphrase=cfg.passphrase,
        ssh_key_path=ssh_key,
        cpus=_timing.guest_cpus(os.cpu_count()),
        tor_control=net.control_socket,
        data_disks=(),
        socks_port=net.socks_port,
        accel=choose_accel(cfg.arch),
        os_family=cfg.os_family,
        unlock_command=_UNLOCK_COMMAND[cfg.os_family],
        direct_ssh_port=_free_port() if cfg.unlock_transport == "direct" else 0,
    )


def _teardown_without_masking(label: str, action: Callable[[], None]) -> None:
    try:
        action()
    except Exception:
        _logger.exception("[harness] %s teardown failed", label)


@contextlib.contextmanager
def prepared(cfg: HarnessConfig) -> Iterator[tuple[Path, TorNet]]:
    cfg.work_dir.mkdir(parents=True, exist_ok=True)
    ssh_key = _generate_ssh_key(cfg.work_dir)
    sudo = _acquire_sudo()
    net = _make_tor_net(cfg)
    try:
        if cfg.unlock_transport != "direct":
            print("\n[harness] bootstrapping Tor client (~30-60s)...", flush=True)
        net.start()
        yield ssh_key, net
    finally:
        _reclaim_work_dir(cfg, required=False)
        _teardown_without_masking("tor network", net.stop)
        if sudo is not None:
            _teardown_without_masking("sudo keepalive", sudo.stop)


def build(cfg: HarnessConfig, ssh_key: Path, net: TorNet) -> QemuSpec:
    print(
        f"[harness] transport={cfg.unlock_transport}, builder={cfg.builder}, "
        "building the image (several minutes)...",
        flush=True,
    )
    _build_image(cfg, ssh_key, net.test_network_conf)
    _pin_host_keys(cfg)
    return _load_spec(cfg, ssh_key, net)


def boot(cfg: HarnessConfig, spec: QemuSpec) -> None:
    boot_unlock.boot_and_unlock(spec, _timing.boot_budget(spec.accel, cfg.unlock_transport))


def boot_without(cfg: HarnessConfig, spec: QemuSpec, retired_onion: str) -> None:
    budget = _timing.boot_budget(spec.accel, cfg.unlock_transport)
    boot_unlock.unlock_without(spec, budget, retired_onion)


def run(cfg: HarnessConfig) -> QemuSpec:
    with prepared(cfg) as (ssh_key, net):
        spec = build(cfg, ssh_key, net)
        boot(cfg, spec)
        return spec
