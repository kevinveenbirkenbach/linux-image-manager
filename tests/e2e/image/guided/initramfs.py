import subprocess
from dataclasses import dataclass
from pathlib import Path

UNLOCK_FILES = {
    "hooks/dropbear",
    "hooks/encryptssh",
    "hooks/netconf",
    "hooks/tor",
    "usr/bin/dropbear",
    "usr/bin/tor",
}
AUTHORIZED_KEYS = "root/.ssh/authorized_keys"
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


def _bsdtar(arguments: list[str], archive: bytes) -> str:
    command = ["bsdtar", *arguments]
    return subprocess.run(command, input=archive, capture_output=True, check=True).stdout.decode()


@dataclass(frozen=True)
class Initramfs:
    image: Path
    modules: Path

    def names(self) -> set[str]:
        listings = [_bsdtar(["-tf", "-"], part) for part in archives(self.image.read_bytes())]
        return {name.removeprefix("./") for name in "".join(listings).splitlines()}

    def assert_unlockable_by(self, public_key: str) -> None:
        names = self.names()
        assert names >= UNLOCK_FILES, UNLOCK_FILES - names
        main = archives(self.image.read_bytes())[-1]
        assert _bsdtar(["-xOf", "-", AUTHORIZED_KEYS], main) == public_key

    def assert_reaches_the_network_of_a_pi_4(self) -> None:
        built_in = (self.modules / "modules.builtin").read_text().split()
        present = {Path(name).name.split(".ko")[0] for name in (*self.names(), *built_in)}
        assert present.issuperset(PI_NETWORK_DRIVERS)
