import base64
from pathlib import Path

from lim.image.security import hostkeys
from tests.e2e.image import _answers
from tests.e2e.image.guided._initramfs import Initramfs, is_private_part_of

SERVED = "etc/dropbear/dropbear_"


def _pins(known_hosts: Path) -> dict[str, bytes]:
    alias = hostkeys.host_key_alias(_answers.HOSTNAME)
    pinned = [line.split() for line in known_hosts.read_text().splitlines()]
    return {kind: base64.b64decode(blob) for name, kind, blob in pinned if name == alias}


def _unserved_pins(initramfs: Initramfs, pins: dict[str, bytes]) -> list[str]:
    names = [name for name in initramfs.names() if name.startswith(SERVED)]
    served = [initramfs.content(name) for name in names]
    return [
        kind
        for kind, blob in pins.items()
        if not any(is_private_part_of(blob, key) for key in served)
    ]


def assert_pins_are_served(initramfs: Initramfs, known_hosts: Path) -> None:
    pins = _pins(known_hosts)
    assert pins, f"{known_hosts.name} pins no host key of the initramfs"
    unserved = _unserved_pins(initramfs, pins)
    assert not unserved, (
        f"{initramfs.image.name} does not hold the pinned host key {', '.join(unserved)}"
    )
