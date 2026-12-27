from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from tests.e2e.dialog import Step
from tests.e2e.image import answers
from tests.e2e.image.guided import disk
from tests.e2e.image.guided.raspios import _boot_side as raspios
from tests.e2e.image.guided.weekly.checks import _shipped_keys

MAPPER = "/dev/mapper/linux-image-manager-{luks}"


@dataclass(frozen=True)
class System:
    options: tuple[str, ...]
    steps: Callable[[str, str], list[Step]]
    download: str
    shipped_keys: Callable[[Path, Path], set[str]]
    assert_found: Callable[[disk.Disk], None]
    starts: tuple[str, ...]
    initramfs: tuple[str, ...]
    started_by_pi_4: str
    unlock: tuple[str, ...]
    crypttabs: tuple[str, ...]


ARCH = System(
    options=("--type", "guided"),
    steps=answers.guided_arch,
    download="*.tar.gz",
    shipped_keys=_shipped_keys.in_tarball,
    assert_found=disk.assert_found_by_uuid,
    starts=("cryptdevice=UUID={luks}:linux-image-manager-{luks}", f"root={MAPPER}"),
    initramfs=("initramfs-*.img",),
    started_by_pi_4="initramfs-linux.img",
    unlock=(
        "hooks/dropbear",
        "hooks/encryptssh",
        "hooks/netconf",
        "hooks/tor",
        "root/.ssh/authorized_keys",
        "usr/bin/cryptsetup",
        "usr/bin/dropbear",
        "usr/bin/tor",
    ),
    crypttabs=(),
)
RASPIOS = System(
    options=("--type", "guided", "--profile", "pi4"),
    steps=answers.guided_pi4,
    download="*.img",
    shipped_keys=_shipped_keys.in_disk_image,
    assert_found=raspios.assert_found_by_new_uuids,
    starts=(f"root={MAPPER}",),
    initramfs=("initramfs8", "initramfs_2712"),
    started_by_pi_4="initramfs8",
    unlock=(
        "root-*/.ssh/authorized_keys",
        "usr/bin/cryptroot-unlock",
        "usr/bin/tor",
        "usr/lib/modules/*/kernel/drivers/md/dm-crypt.ko*",
        "usr/sbin/cryptsetup",
        "usr/sbin/dropbear",
    ),
    crypttabs=("cryptroot/crypttab",),
)
