import hashlib
from pathlib import Path

from lim.image.security.tamper import aptchain

ROOT = Path("/")
FORGED = "forged-by-the-test"
SUITE = "deb.debian.org_debian_dists_trixie_"


def _names() -> set[str]:
    return {name for name, _version, _digest in aptchain.signed_packages(ROOT)}


def _forged_index() -> str:
    index = aptchain.LISTS_DIR / f"{SUITE}{FORGED}_Packages"
    index.write_text(f"Package: {FORGED}\nVersion: 1\nSHA256: {'0' * 64}\n")
    digest = hashlib.sha256(index.read_bytes()).hexdigest()
    return f"SHA256:\n {digest} {index.stat().st_size} {FORGED}/Packages\n"


def main() -> None:
    release = aptchain.LISTS_DIR / f"{SUITE}InRelease"
    genuine, listing = release.read_text(), _forged_index()
    print("GENUINE", "bash" in _names())
    release.write_text(f"{listing}\n{genuine}{listing}")
    print("SURROUNDED", "bash" in _names(), FORGED in _names())
    release.write_text(genuine.replace("SHA256:\n", listing, 1))
    print("CHANGED", "bash" in _names(), FORGED in _names())


if __name__ == "__main__":
    main()
