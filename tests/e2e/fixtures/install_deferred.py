import sys
from pathlib import Path

from lim import packages

ROOT = Path("/")


def main(boundary: str) -> None:
    with packages.deferred_initramfs_builds(ROOT):
        packages.install_packages("raspios", ROOT, "cryptsetup-initramfs")
    sys.stdout.write(f"{boundary}\n")
    sys.stdout.flush()
    packages.install_packages("raspios", ROOT, "dropbear-initramfs")


if __name__ == "__main__":
    main(*sys.argv[1:])
