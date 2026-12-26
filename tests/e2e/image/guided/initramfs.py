from dataclasses import dataclass
from pathlib import Path

from tests.e2e.image import blockdev

AUTHORIZED_KEYS = "root/.ssh/authorized_keys"
UNLOCK_FILES = {
    AUTHORIZED_KEYS,
    "hooks/dropbear",
    "hooks/encryptssh",
    "hooks/netconf",
    "hooks/tor",
    "usr/bin/cryptsetup",
    "usr/bin/dropbear",
    "usr/bin/tor",
}
PI_NETWORK_DRIVERS = ("genet", "broadcom")
CPIO_START = b"070701"
CPIO_END = b"TRAILER!!!\0"


def archives(initramfs: bytes) -> list[bytes]:
    found = [initramfs]
    while found[-1].startswith(CPIO_START):
        rest = found[-1].partition(CPIO_END)[2].lstrip(b"\0")
        if not rest:
            break
        found.append(rest)
    return found


@dataclass(frozen=True)
class Initramfs:
    image: Path
    modules: Path

    def _bsdtar(self, arguments: list[str], archive: bytes) -> bytes:
        done = blockdev.run(["bsdtar", *arguments], archive)
        told = done.stderr.decode(errors="replace").strip()
        assert not done.returncode, f"{self.image.name} cannot be read: {told}"
        return done.stdout

    def names(self) -> set[str]:
        parts = archives(self.image.read_bytes())
        listings = [self._bsdtar(["-tf", "-"], part) for part in parts]
        return {name.removeprefix("./") for name in b"".join(listings).decode().splitlines()}

    def content(self, name: str) -> bytes:
        return self._bsdtar(["-xOf", "-", name], archives(self.image.read_bytes())[-1])

    def assert_unlockable_by(self, public_key: str) -> None:
        missing = sorted(UNLOCK_FILES - self.names())
        assert not missing, f"{self.image.name} lacks {', '.join(missing)}"
        held = self.content(AUTHORIZED_KEYS).decode()
        assert held == public_key, f"{self.image.name} holds the key {held!r}, not {public_key!r}"

    def assert_reaches_the_network_of_a_pi_4(self) -> None:
        built_in = (self.modules / "modules.builtin").read_text().split()
        present = {Path(name).name.split(".ko")[0] for name in (*self.names(), *built_in)}
        assert present.issuperset(PI_NETWORK_DRIVERS)
