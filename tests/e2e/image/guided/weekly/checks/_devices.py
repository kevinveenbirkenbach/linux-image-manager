import re

from tests.e2e.image.guided._opened_disk import Disk
from tests.e2e.image.guided.weekly.checks._systems import System

NAMED = re.compile(r"/dev/[^\s:]+|(?:PART)?(?:UUID|LABEL)=[^\s:]+")


def _entries(disk: Disk, name: str) -> str:
    lines = (disk.root / "etc" / name).read_text().splitlines()
    return "\n".join(line for line in lines if not line.lstrip().startswith("#"))


def assert_only_this_disk_is_named(disk: Disk, system: System) -> None:
    root = f"/dev/mapper/linux-image-manager-{disk.luks_uuid}"
    luks = f"UUID={disk.luks_uuid}"
    wanted = [start.format(luks=disk.luks_uuid) for start in system.starts]
    expected = {
        "etc/fstab": (_entries(disk, "fstab"), {f"UUID={disk.boot_uuid}", root}),
        "etc/crypttab": (_entries(disk, "crypttab"), {luks}),
        "the kernel command line": (
            " ".join(disk.kernel_arguments()),
            set(NAMED.findall(" ".join(wanted))),
        ),
    }
    for place, (text, own) in expected.items():
        named = set(NAMED.findall(text))
        foreign, absent = sorted(named - own), sorted(own - named)
        assert not foreign, f"{place} names {', '.join(foreign)}, which is not on this disk"
        assert not absent, f"{place} does not name {', '.join(absent)}"
    starts = [
        word for word in disk.kernel_arguments() if word.startswith(("root=", "cryptdevice="))
    ]
    assert sorted(starts) == wanted, f"the kernel command line starts from {' '.join(starts)}"
