import re
from dataclasses import dataclass

from lim.image.security.tang.hashes import Difference, named

PROTECTED = {
    "cmdline.txt": "Kernel command line of the Raspberry Pi firmware.",
    "config.txt": "Raspberry Pi firmware config; it can load another kernel or initramfs.",
    "boot.txt": "U-Boot script source that lim writes the kernel command line into.",
    "boot.scr": "Compiled U-Boot script that carries lim's kernel command line.",
}
GENERATED = re.compile(r"(?:^|/)(?:initramfs|initrd)[^/]*$")


@dataclass(frozen=True)
class Verdict:
    tamper: tuple[str, ...]
    failed_update: tuple[str, ...]
    explained: tuple[str, ...]


def is_protected(relative: str) -> bool:
    return named(relative, PROTECTED)


def is_generated(relative: str) -> bool:
    return GENERATED.search(relative) is not None


def _kind(path: str, current: dict[str, str], shipped: set[tuple[str, str]]) -> str:
    if is_protected(path):
        return "tamper"
    if is_generated(path):
        return "failed_update"
    if path in current and (path, current[path]) in shipped:
        return "explained"
    return "tamper"


def classify(
    difference: Difference, current: dict[str, str], shipped: set[tuple[str, str]] | None
) -> Verdict:
    paths = sorted({*difference.changed, *difference.added, *difference.removed})
    if shipped is None:
        return Verdict(tuple(paths), (), ())
    kinds = {path: _kind(path, current, shipped) for path in paths}
    return Verdict(
        *(
            tuple(path for path in paths if kinds[path] == kind)
            for kind in ("tamper", "failed_update", "explained")
        )
    )


def own_takeover(
    stored: dict[str, str], current: dict[str, str], shipped: set[tuple[str, str]]
) -> dict[str, str]:
    taken = {
        path: digest
        for path, digest in current.items()
        if (path, digest) in shipped and not is_protected(path) and not is_generated(path)
    }
    return {**stored, **taken}
