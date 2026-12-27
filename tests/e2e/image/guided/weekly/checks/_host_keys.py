import base64
import hashlib
import tarfile
from pathlib import Path

from lim.image.security import hostkeys
from tests.e2e.image import answers
from tests.e2e.image.guided.initramfs import Initramfs

SHIPPED = "etc/ssh/ssh_host_"
SERVED = "etc/dropbear/dropbear_"


def shipped_in(tarball: Path) -> set[str]:
    with tarfile.open(tarball, "r|gz") as archive:
        return {
            hashlib.sha256(archive.extractfile(member).read()).hexdigest()
            for member in archive
            if member.isfile() and member.name.removeprefix("./").startswith(SHIPPED)
        }


def assert_shipped_keys_are_gone(root: Path, shipped: set[str]) -> None:
    kept = [
        str(path.relative_to(root))
        for path in sorted(root.glob(f"{SHIPPED}*"))
        if hashlib.sha256(path.read_bytes()).hexdigest() in shipped
    ]
    assert not kept, f"the disk still holds host keys that came with the image: {', '.join(kept)}"


def _pins(known_hosts: Path) -> dict[str, bytes]:
    alias = hostkeys.host_key_alias(answers.HOSTNAME)
    pinned = [line.split() for line in known_hosts.read_text().splitlines()]
    return {kind: base64.b64decode(blob) for name, kind, blob in pinned if name == alias}


def _unserved_pins(initramfs: Initramfs, pins: dict[str, bytes]) -> list[str]:
    names = [name for name in initramfs.names() if name.startswith(SERVED)]
    served = [initramfs.content(name) for name in names]
    return [kind for kind, blob in pins.items() if not any(key.startswith(blob) for key in served)]


def assert_pins_are_served(initramfs: Initramfs, known_hosts: Path) -> None:
    pins = _pins(known_hosts)
    assert pins, f"{known_hosts.name} pins no host key of the initramfs"
    unserved = _unserved_pins(initramfs, pins)
    assert not unserved, (
        f"{initramfs.image.name} does not hold the pinned host key {', '.join(unserved)}"
    )
