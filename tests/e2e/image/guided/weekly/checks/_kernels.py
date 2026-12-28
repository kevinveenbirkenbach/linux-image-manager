from tests.e2e.image.guided._initramfs import Initramfs
from tests.e2e.image.guided._opened_disk import Disk


def _belonging_to(disk: Disk, started: tuple[str, ...], release: str) -> list[Initramfs]:
    modules = disk.root / "usr/lib/modules" / release
    images = [image for pattern in started for image in sorted(disk.boot.glob(pattern))]
    folder = f"usr/lib/modules/{release}/"
    return [
        initramfs
        for initramfs in [Initramfs(image, modules) for image in images]
        if any(name.startswith(folder) for name in initramfs.names())
    ]


def initramfs_of_every_kernel(disk: Disk, started: tuple[str, ...]) -> list[Initramfs]:
    lists = sorted(disk.root.glob("usr/lib/modules/*/modules.builtin"))
    found = {path.parent.name: _belonging_to(disk, started, path.parent.name) for path in lists}
    assert found, "no kernel is installed on this disk"
    without = [release for release, built in found.items() if not built]
    assert not without, f"no initramfs belongs to the installed kernel {', '.join(without)}"
    return [initramfs for built in found.values() for initramfs in built]
