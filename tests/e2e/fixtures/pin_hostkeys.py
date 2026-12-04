import importlib
import sys
from pathlib import Path


def main(module: str, backend: str) -> None:
    backend_class = getattr(importlib.import_module(f"lim.image.initramfs.{module}"), backend)
    for key in backend_class().host_public_keys(Path("/")):
        sys.stdout.write(f"PINNED {key}\n")


if __name__ == "__main__":
    main(*sys.argv[1:])
