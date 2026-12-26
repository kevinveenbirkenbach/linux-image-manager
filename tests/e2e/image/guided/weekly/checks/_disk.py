import contextlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from lim.image.security import hostkeys
from tests.e2e.fixtures import account
from tests.e2e.image import answers, blockdev
from tests.e2e.image.guided import build, disk
from tests.e2e.image.guided.weekly import _build
from tests.e2e.image.guided.weekly.checks import _devices, _host_keys, _kernels


@dataclass(frozen=True)
class Finished:
    disk: disk.Disk
    public_key: str
    known_hosts: Path
    shipped_keys: set[str]


def _opens_with_the_passphrase(partition: str) -> bool:
    argv = ["cryptsetup", "open", "--test-passphrase", "--type", "luks", "--key-file", "-"]
    return blockdev.run([*argv, partition], answers.LUKS_PHRASE.encode()).returncode == 0


@contextlib.contextmanager
def opened(order: build.Order, workdir: Path) -> Iterator[Finished]:
    root = f"{order.target}p2"
    assert blockdev.is_luks(root), f"the root partition {root} is not LUKS"
    assert _opens_with_the_passphrase(root), (
        f"the root partition {root} does not open with the passphrase given to lim"
    )
    known_hosts = hostkeys.known_hosts_path(account.HOME_BASE / order.operator)
    shipped = _host_keys.shipped_in(_build.downloaded_image(order.operator))
    with disk.opened(order.target, workdir) as finished:
        yield Finished(finished, build.PUBLIC_KEY, known_hosts, shipped)


def assert_complete(finished: Finished) -> None:
    _devices.assert_only_this_disk_is_named(finished.disk)
    disk.assert_found_by_uuid(finished.disk)
    _host_keys.assert_shipped_keys_are_gone(finished.disk.root, finished.shipped_keys)
    for initramfs in _kernels.initramfs_of_every_kernel(finished.disk):
        initramfs.assert_unlockable_by(finished.public_key)
        _host_keys.assert_pins_are_served(initramfs, finished.known_hosts)
