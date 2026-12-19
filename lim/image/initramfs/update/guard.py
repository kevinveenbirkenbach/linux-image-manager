import re
from pathlib import Path

from lim.core import runner, ui
from lim.core.errors import LimError
from lim.image.initramfs.base import InitramfsBackend

UNLOCK_ENTRIES = {
    "dropbear": re.compile(r"(^|/)s?bin/dropbear$"),
    "authorized_keys": re.compile(r"(^|/)\.ssh/authorized_keys$"),
}
TOR_ENTRIES = {
    "tor": re.compile(r"(^|/)s?bin/tor$"),
    "onion key": re.compile(r"(^|/)etc/tor/onion/hs_ed25519_secret_key$"),
}


def missing_entries(listing: str, *, tor: bool) -> list[str]:
    required = {**UNLOCK_ENTRIES, **TOR_ENTRIES} if tor else UNLOCK_ENTRIES
    lines = [line.strip() for line in listing.splitlines()]
    return [
        label
        for label, pattern in required.items()
        if not any(pattern.search(line) for line in lines)
    ]


def _stamp(image: Path) -> tuple[int, int]:
    status = image.stat()
    return status.st_ino, status.st_mtime_ns


def stamps(images: list[Path]) -> dict[Path, tuple[int, int]]:
    return {image: _stamp(image) for image in images}


def require_rewritten(images: list[Path], before: dict[Path, tuple[int, int]]) -> None:
    unchanged = [
        str(image) for image in images if image in before and before[image] == _stamp(image)
    ]
    if unchanged:
        raise LimError(
            f"The rebuild left {', '.join(unchanged)} untouched, so it holds none of this run's "
            "changes; check that the initramfs rebuild is not disabled (for example "
            "update_initramfs=no in /etc/initramfs-tools/update-initramfs.conf)."
        )


def require_unlock_entries(backend: InitramfsBackend, root: Path, boot: Path, *, tor: bool) -> None:
    images = backend.initramfs_images(root, boot)
    if not images:
        raise LimError(f"No rebuilt initramfs image found under {root / 'boot'} or {boot}.")
    for image in images:
        listing = runner.output([backend.initramfs_lister(), str(image)], sudo=True)
        missing = missing_entries(listing, tor=tor)
        if missing:
            raise LimError(
                f"The new initramfs {image} lacks {', '.join(missing)}; booting it would lock "
                "the remote unlock out."
            )
    ui.success(f"The new initramfs holds the unlock entries: {', '.join(map(str, images))}.")
