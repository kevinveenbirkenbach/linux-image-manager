import re
from pathlib import Path

from lim.core import fsutil, ui
from lim.core.errors import LimError
from lim.image.initramfs.base import InitramfsBackend
from lim.image.security.tang import boot_files, hashes
from lim.image.session import chroot_output

UNLOCK_ENTRIES = {
    "dropbear": re.compile(r"(^|[/ ])s?bin/dropbear$"),
    "authorized_keys": re.compile(r"(^|[/ ])\.ssh/authorized_keys$"),
}
TOR_ENTRIES = {
    "tor": re.compile(r"(^|[/ ])s?bin/tor$"),
    "onion key": re.compile(r"(^|[/ ])etc/tor/onion/hs_ed25519_secret_key$"),
}


def missing_entries(
    listing: str, root_entries: dict[str, re.Pattern[str]], *, tor: bool
) -> list[str]:
    required = {**UNLOCK_ENTRIES, **(TOR_ENTRIES if tor else {}), **root_entries}
    lines = [line.strip() for line in listing.splitlines()]
    return [
        label
        for label, pattern in required.items()
        if not any(pattern.search(line) for line in lines)
    ]


def _accepted(image: Path, boot: Path, refresh: boot_files.Refresh) -> bool:
    names = {entry["path"] for entry in refresh.accepted}
    return hashes.escaped(image.name) in names and image.parent.samefile(boot)


def _refuse_untouched(images: list[str]) -> None:
    if images:
        raise LimError(
            f"The rebuild left {', '.join(images)} untouched, so it holds none of this run's "
            "changes; check that the initramfs rebuild is not disabled (for example "
            "update_initramfs=no in /etc/initramfs-tools/update-initramfs.conf). Delete the file "
            "only when nothing builds it any more, for example because its kernel is gone, and "
            "then together with a kernel file that is left for it (kernel_2712.img with "
            "initramfs_2712), which could not open the encrypted root alone. On a boot partition "
            "that lim watches, delete them with the disk plugged in here and name them with "
            "--accept-boot-file in the next boot-update; else they count as tampering. "
            "--accept-boot-file lets a file that is still there stay only in a run that changes "
            "no unlock key or address and adds no Tang binding."
        )


def _require_bootable(backend: InitramfsBackend, root: Path, boot: Path) -> None:
    if not any(image.parent.samefile(boot) for image in backend.initramfs_images(root, boot)):
        raise LimError(
            f"No initramfs lies on the boot partition {boot} after the rebuild, so nothing there "
            "could open the encrypted root at the next boot. Check that whatever copies it there "
            "is installed and enabled, for example the raspi-firmware package."
        )


def rebuild(
    backend: InitramfsBackend,
    root: Path,
    boot: Path,
    refresh: boot_files.Refresh,
    *,
    changes_unlock: bool,
) -> set[str]:
    before = {image: fsutil.written_at(image) for image in backend.initramfs_images(root, boot)}
    backend.rebuild_initramfs(root)
    untouched = [image for image, written in before.items() if fsutil.written_at(image) == written]
    _refuse_untouched(
        [
            hashes.escaped(str(image))
            for image in untouched
            if changes_unlock or not _accepted(image, boot, refresh)
        ]
    )
    _require_bootable(backend, root, boot)
    for image in untouched:
        ui.warning(
            f"{hashes.escaped(str(image))} stays as it was, because --accept-boot-file names it: "
            "nothing that this run added is in it, and what the run removed, keys included, still "
            "is."
        )
    boot_files.refuse_stale(root, boot, refresh)
    return {image.name for image in untouched if image.parent.samefile(boot)}


def require_unlock_entries(
    backend: InitramfsBackend,
    root: Path,
    boot: Path,
    *,
    tor: bool,
    skip: set[str] | frozenset[str] = frozenset(),
) -> None:
    images = [
        image
        for image in backend.initramfs_images(root, boot)
        if not (image.parent.samefile(boot) and image.name in skip)
    ]
    if skip and not images:
        return
    if not images:
        raise LimError(f"No rebuilt initramfs image found under {root / 'boot'} or {boot}.")
    for image in images:
        listing = chroot_output(root, [*backend.initramfs_lister(), f"/{image.relative_to(root)}"])
        missing = missing_entries(listing, backend.root_entries(), tor=tor)
        if missing:
            raise LimError(
                f"The new initramfs {image} lacks {', '.join(missing)}; after a boot with "
                "it the disk could not be unlocked from afar."
            )
    ui.success(f"The new initramfs holds the unlock entries: {', '.join(map(str, images))}.")
