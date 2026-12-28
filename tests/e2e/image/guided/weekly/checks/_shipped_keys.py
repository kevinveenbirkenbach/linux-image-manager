import hashlib
import tarfile
from pathlib import Path

from tests.e2e.image import _blockdev

SHIPPED = "etc/ssh/ssh_host_"


def in_tarball(tarball: Path, _workdir: Path) -> dict[str, str]:
    with tarfile.open(tarball, "r|gz") as archive:
        return {
            member.name.removeprefix("./"): hashlib.sha256(
                archive.extractfile(member).read()
            ).hexdigest()
            for member in archive
            if member.isfile() and member.name.removeprefix("./").startswith(SHIPPED)
        }


def _assert_released(image: Path, mountpoint: Path) -> None:
    _blockdev.value(["udevadm", "settle"])
    left = [f"the loop device {device}" for device in _blockdev.loops_on(image)]
    if mountpoint.is_mount():
        left.append(f"the mount {mountpoint}")
    assert not left, f"reading {image.name} left on this machine: {', '.join(left)}"


def in_disk_image(image: Path, workdir: Path) -> dict[str, str]:
    mountpoint = workdir / "shipped-root"
    with (
        _blockdev.attached_loop(image) as device,
        _blockdev.mounted(f"{device}p2", mountpoint) as root,
    ):
        assert (root / SHIPPED).parent.is_dir(), f"{image.name} holds no {SHIPPED}* folder"
        keys = root.glob(f"{SHIPPED}*")
        shipped = {
            str(key.relative_to(root)): hashlib.sha256(key.read_bytes()).hexdigest() for key in keys
        }
    _assert_released(image, mountpoint)
    return shipped


def assert_gone(root: Path, shipped: dict[str, str]) -> None:
    kept = [
        str(path.relative_to(root))
        for path in sorted(root.glob(f"{SHIPPED}*"))
        if hashlib.sha256(path.read_bytes()).hexdigest() in shipped.values()
    ]
    assert not kept, f"the disk still holds host keys that came with the image: {', '.join(kept)}"
