import re
from dataclasses import dataclass
from pathlib import Path

from lim.core import fsutil, ui
from lim.core.errors import LimError
from lim.image.initramfs import old_keys
from lim.image.initramfs.base import InitramfsBackend
from lim.image.initramfs.update.options import BootUpdateOptions
from lim.image.security.tang import binding, boot_files, hashes
from lim.image.security.tang.options import TangOptions
from lim.image.session import ImageSession, chroot_output

UNLOCK_ENTRIES = {
    "dropbear": re.compile(r"(^|[/ ])s?bin/dropbear$"),
    "authorized_keys": re.compile(r"(^|[/ ])\.ssh/authorized_keys$"),
}
TOR_ENTRIES = {
    "tor": re.compile(r"(^|[/ ])s?bin/tor$"),
    "onion key": re.compile(r"(^|[/ ])etc/tor/onion/hs_ed25519_secret_key$"),
}


@dataclass(frozen=True)
class AsBefore:
    images: frozenset[str]
    absent: frozenset[str]


ALL_NEW = AsBefore(frozenset(), frozenset())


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


def _accepted(image: Path, boot: Path, refresh: boot_files.Refresh) -> str | None:
    if not image.parent.samefile(boot):
        return None
    accepted = {entry["path"]: entry["new"] for entry in refresh.accepted}
    return accepted.get(hashes.escaped(image.name))


def _untouched(image: Path, written: int | None, accepted: str | None) -> bool:
    if fsutil.written_at(image) != written:
        return False
    return accepted is None or hashes.sha256_file(image) == accepted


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


def _name_untouched(untouched: list[Path]) -> None:
    for image in untouched:
        ui.warning(
            f"{hashes.escaped(str(image))} stays as it was, because --accept-boot-file names it: "
            "nothing that this run added is in it, and what the run removed, keys included, still "
            "is."
        )


def rebuild(
    backend: InitramfsBackend,
    root: Path,
    boot: Path,
    refresh: boot_files.Refresh,
    *,
    changes_unlock: bool,
) -> frozenset[str]:
    before = {image: fsutil.written_at(image) for image in backend.initramfs_images(root, boot)}
    backend.rebuild_initramfs(root)
    accepted = {image: _accepted(image, boot, refresh) for image in before}
    untouched = [
        image for image, written in before.items() if _untouched(image, written, accepted[image])
    ]
    _refuse_untouched(
        [
            hashes.escaped(str(image))
            for image in untouched
            if changes_unlock or accepted[image] is None
        ]
    )
    _require_bootable(backend, root, boot)
    _name_untouched(untouched)
    boot_files.refuse_stale(root, boot, refresh)
    return frozenset(image.name for image in untouched if image.parent.samefile(boot))


def _listing(backend: InitramfsBackend, root: Path, image: Path) -> str:
    return chroot_output(root, [*backend.initramfs_lister(), f"/{image.relative_to(root)}"])


def _never_held_dropbear(backend: InitramfsBackend, root: Path, boot: Path) -> bool:
    listings = [_listing(backend, root, image) for image in backend.initramfs_images(root, boot)]
    return bool(listings) and all(
        listing and "dropbear" in missing_entries(listing, {}, tor=False) for listing in listings
    )


def absent_before(
    backend: InitramfsBackend, root: Path, boot: Path, *, needed: bool
) -> frozenset[str]:
    if needed:
        return frozenset()
    try:
        never_held = _never_held_dropbear(backend, root, boot)
    except LimError as exc:
        ui.warning(
            "lim cannot read the old initramfs and takes it for one with dropbear: "
            f"{hashes.escaped(str(exc))}"
        )
        return frozenset()
    return frozenset(UNLOCK_ENTRIES) if never_held else frozenset()


def _say_it_is_the_last_way() -> None:
    ui.warning(
        "No initramfs on this disk holds dropbear, so Tang is the last way to unlock it from afar. "
        "Without Tang the disk opens only with the passphrase typed at the device itself."
    )


def before_removal(
    options: BootUpdateOptions, session: ImageSession, backend: InitramfsBackend, tang: TangOptions
) -> frozenset[str]:
    root, boot = session.root_mount_path, Path(session.boot_bind_target())
    needed = options.changes_unlock() or not tang.remove
    absent = absent_before(backend, root, boot, needed=needed)
    if absent and binding.to_tang(session.root_partition_path):
        _say_it_is_the_last_way()
        if not options.auto_confirm and not ui.confirm("Remove the Tang unlock all the same?"):
            ui.info("Nothing was changed.")
            raise SystemExit(0)
    return absent


def check_removal(
    options: BootUpdateOptions, session: ImageSession, backend: InitramfsBackend, tang: TangOptions
) -> None:
    if not tang.remove or not binding.to_tang(session.root_partition_path):
        return
    root = session.root_mount_path
    session.mount_chroot_binds()
    boot_files.check(root, session.boot_mount_path, options.accept_boot_files)
    try:
        if _never_held_dropbear(backend, root, Path(session.boot_bind_target())):
            _say_it_is_the_last_way()
    except LimError as exc:
        ui.warning(
            "lim cannot read the initramfs of this disk here, so it cannot say whether Tang is the "
            f"last way to unlock it from afar: {hashes.escaped(str(exc))}"
        )


def _refuse_lost(lacking: dict[Path, list[str]], absent: frozenset[str]) -> None:
    for image, missing in lacking.items():
        lost = [label for label in missing if label not in absent]
        if lost:
            raise LimError(
                f"The new initramfs {image} lacks {', '.join(lost)}; after a boot with "
                "it the disk could not be unlocked from afar."
            )


def _report(lacking: dict[Path, list[str]]) -> None:
    names = ", ".join(map(str, lacking))
    if any(lacking.values()):
        ui.warning(
            f"The initramfs had no dropbear before this run either: {names}. This disk cannot be "
            "unlocked from afar; type the passphrase at the device itself."
        )
    else:
        ui.success(f"The new initramfs holds the unlock entries: {names}.")


def require_unlock_entries(
    backend: InitramfsBackend,
    root: Path,
    boot: Path,
    *,
    tor: bool,
    as_before: AsBefore,
) -> None:
    images = [
        image
        for image in backend.initramfs_images(root, boot)
        if not (image.parent.samefile(boot) and image.name in as_before.images)
    ]
    if as_before.images and not images:
        return
    if not images:
        raise LimError(f"No rebuilt initramfs image found under {root / 'boot'} or {boot}.")
    opens = backend.passphrase_entries() if as_before.absent else backend.root_entries()
    lacking = {
        image: missing_entries(_listing(backend, root, image), opens, tor=tor) for image in images
    }
    _refuse_lost(lacking, as_before.absent)
    _report(lacking)
    if not as_before.images:
        old_keys.replacement_ended(root)
