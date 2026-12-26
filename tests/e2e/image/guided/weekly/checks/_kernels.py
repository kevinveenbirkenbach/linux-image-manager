from tests.e2e.image.guided.disk import Disk
from tests.e2e.image.guided.initramfs import Initramfs


def _belonging_to(disk: Disk, release: str) -> list[Initramfs]:
    modules = disk.root / "usr/lib/modules" / release
    built = [Initramfs(image, modules) for image in sorted(disk.boot.glob("initramfs-*.img"))]
    folder = f"usr/lib/modules/{release}/"
    return [
        initramfs
        for initramfs in built
        if any(name.startswith(folder) for name in initramfs.names())
    ]


def initramfs_of_every_kernel(disk: Disk) -> list[Initramfs]:
    lists = disk.root.glob("usr/lib/modules/*/modules.builtin")
    found = {path.parent.name: _belonging_to(disk, path.parent.name) for path in sorted(lists)}
    assert found, "no kernel is installed on this disk"
    without = [release for release, built in found.items() if not built]
    assert not without, f"no initramfs belongs to the installed kernel {', '.join(without)}"
    return [initramfs for built in found.values() for initramfs in built]
