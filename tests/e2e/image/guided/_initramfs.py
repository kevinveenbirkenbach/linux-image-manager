import re
from dataclasses import dataclass
from fnmatch import filter as matching
from pathlib import Path

from tests.e2e.image import _blockdev

AUTHORIZED_KEYS = "root*/.ssh/authorized_keys"
ED25519 = b"\0\0\0\x0bssh-ed25519"
ED25519_LENGTH = 32
PI_NETWORK_DRIVERS = ("genet", "broadcom")
ONION_HOSTNAME = "etc/tor/onion/hostname"
CPIO_START = b"070701"
CPIO_END = re.compile(rb"0000000[bB]0{8}TRAILER!!!\0")


def archives(initramfs: bytes) -> list[bytes]:
    found = [initramfs]
    while found[-1].startswith(CPIO_START):
        _, *behind = CPIO_END.split(found[-1], maxsplit=1)
        rest = b"".join(behind).lstrip(b"\0")
        if not rest:
            break
        found.append(rest)
    return found


def is_private_part_of(public: bytes, dropbear_key: bytes) -> bool:
    if public.startswith(ED25519):
        same = dropbear_key.endswith(public[-ED25519_LENGTH:])
        return same and dropbear_key.startswith(ED25519)
    return dropbear_key.startswith(public)


@dataclass(frozen=True)
class Initramfs:
    image: Path
    modules: Path

    def _bsdtar(self, arguments: list[str], archive: bytes) -> bytes:
        done = _blockdev.run(["bsdtar", *arguments], archive)
        told = done.stderr.decode(errors="replace").strip()
        assert not done.returncode, f"{self.image.name} cannot be read: {told}"
        return done.stdout

    def names(self) -> set[str]:
        parts = archives(self.image.read_bytes())
        listings = [self._bsdtar(["-tf", "-"], part) for part in parts]
        return {name.removeprefix("./") for name in b"".join(listings).decode().splitlines()}

    def content(self, name: str) -> bytes:
        return self._bsdtar(["-xOf", "-", name], archives(self.image.read_bytes())[-1])

    def assert_unlockable_by(self, public_key: str, needed: tuple[str, ...]) -> None:
        names = self.names()
        missing = [pattern for pattern in needed if not matching(names, pattern)]
        assert not missing, f"{self.image.name} lacks {', '.join(missing)}"
        [authorized_keys] = matching(names, AUTHORIZED_KEYS)
        held = self.content(authorized_keys).decode()
        assert held == public_key, f"{self.image.name} holds the key {held!r}, not {public_key!r}"

    def assert_opens(self, luks_uuid: str, crypttabs: tuple[str, ...]) -> None:
        names = self.names()
        root = [f"linux-image-manager-{luks_uuid}", f"UUID={luks_uuid}"]
        for table in crypttabs:
            assert table in names, f"{self.image.name} lacks {table}"
            rows = [line.split() for line in self.content(table).decode().splitlines()]
            opened = [row[:2] for row in rows if row and not row[0].startswith("#")]
            assert opened == [root], f"{self.image.name} opens another disk: {opened}"

    def assert_answers_at(self, address: str) -> None:
        held = self.content(ONION_HOSTNAME).decode().strip()
        assert held == address, (
            f"{self.image.name} answers at {held!r}, the saved record names {address!r}"
        )

    def assert_reaches_the_network_of_a_pi_4(self) -> None:
        built_in = (self.modules / "modules.builtin").read_text().split()
        present = {Path(name).name.split(".ko")[0] for name in (*self.names(), *built_in)}
        assert present.issuperset(PI_NETWORK_DRIVERS)
