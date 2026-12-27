import hashlib
import tarfile
from pathlib import Path

from tests.e2e.image import blockdev

SHIPPED = "etc/ssh/ssh_host_"


def in_tarball(tarball: Path, _workdir: Path) -> set[str]:
    with tarfile.open(tarball, "r|gz") as archive:
        return {
            hashlib.sha256(archive.extractfile(member).read()).hexdigest()
            for member in archive
            if member.isfile() and member.name.removeprefix("./").startswith(SHIPPED)
        }


def in_disk_image(image: Path, workdir: Path) -> set[str]:
    with (
        blockdev.attached_loop(image) as device,
        blockdev.mounted(f"{device}p2", workdir / "shipped-root") as root,
    ):
        assert (root / SHIPPED).parent.is_dir(), f"{image.name} holds no {SHIPPED}* folder"
        return {hashlib.sha256(key.read_bytes()).hexdigest() for key in root.glob(f"{SHIPPED}*")}


def assert_gone(root: Path, shipped: set[str]) -> None:
    kept = [
        str(path.relative_to(root))
        for path in sorted(root.glob(f"{SHIPPED}*"))
        if hashlib.sha256(path.read_bytes()).hexdigest() in shipped
    ]
    assert not kept, f"the disk still holds host keys that came with the image: {', '.join(kept)}"
