import argparse
import sys
from pathlib import Path

from lim.core.errors import LimError
from lim.image.security.tamper import transaction

ROOT = Path("/")


def _run(phase: str) -> None:
    if phase == "pre":
        transaction.pre(ROOT, sys.stdin.read().splitlines())
    elif phase == "post":
        transaction.post(ROOT)
    else:
        transaction.boot(ROOT)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="tamper-hook")
    parser.add_argument("phase", choices=("pre", "post", "boot"))
    phase = parser.parse_args(argv).phase
    try:
        _run(phase)
    except LimError as exc:
        transaction.log(f"{phase} check failed: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
