import contextlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from lim.image.security import hostkeys
from tests.e2e.fixtures import account
from tests.e2e.image import answers, blockdev
from tests.e2e.image.guided import build, disk
from tests.e2e.image.guided.weekly import _build
from tests.e2e.image.guided.weekly.checks import (
    _devices,
    _host_keys,
    _kernels,
    _shipped_keys,
)
from tests.e2e.image.guided.weekly.checks._systems import System


@dataclass(frozen=True)
class Finished:
    system: System
    disk: disk.Disk
    public_key: str
    known_hosts: Path
    shipped_keys: set[str]


def _opens_with_the_passphrase(partition: str) -> bool:
    argv = ["cryptsetup", "open", "--test-passphrase", "--type", "luks", "--key-file", "-"]
    return blockdev.run([*argv, partition], answers.LUKS_PHRASE.encode()).returncode == 0


def read(system: System, operator: str, finished: disk.Disk, workdir: Path) -> Finished:
    known_hosts = hostkeys.known_hosts_path(account.HOME_BASE / operator)
    downloaded = _build.downloaded_image(operator, system.download)
    shipped = system.shipped_keys(downloaded, workdir)
    return Finished(system, finished, build.PUBLIC_KEY, known_hosts, shipped)


@contextlib.contextmanager
def opened(system: System, order: build.Order, workdir: Path) -> Iterator[Finished]:
    root = f"{order.target}p2"
    assert blockdev.is_luks(root), f"the root partition {root} is not LUKS"
    assert _opens_with_the_passphrase(root), (
        f"the root partition {root} does not open with the passphrase given to lim"
    )
    with disk.opened(order.target, workdir) as finished:
        yield read(system, order.operator, finished, workdir)


def assert_complete(finished: Finished) -> None:
    system = finished.system
    _devices.assert_only_this_disk_is_named(finished.disk, system)
    system.assert_found(finished.disk)
    _shipped_keys.assert_gone(finished.disk.root, finished.shipped_keys)
    for initramfs in _kernels.initramfs_of_every_kernel(finished.disk, system.initramfs):
        initramfs.assert_unlockable_by(finished.public_key, system.unlock)
        initramfs.assert_opens(finished.disk.luks_uuid, system.crypttabs)
        _host_keys.assert_pins_are_served(initramfs, finished.known_hosts)
