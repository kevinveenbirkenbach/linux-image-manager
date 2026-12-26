from pathlib import Path

from lim.core import fsutil, ui
from lim.image.initramfs.base import InitramfsBackend

FSTAB_PATH = "etc/fstab"
BOOT_MASK_OPTIONS = ("fmask=0177", "dmask=0077")
_MASK_OPTION_PREFIXES = ("umask=", "fmask=", "dmask=")
_OWNED_BY_ROOT = ("uid=0", "uid=root")
_MOUNTED_BY_ANYONE = ("user", "users")
_OPTIONS_FIELD = 3
_OTHERS = 0o077


def _is_boot_mount(line: str) -> bool:
    fields = line.split()
    return (
        not line.lstrip().startswith("#")
        and len(fields) > _OPTIONS_FIELD
        and fsutil.is_vfat_boot_entry(fields)
    )


def _keeps_others_out(masks: list[str]) -> bool:
    names = {mask.partition("=")[0] for mask in masks}
    return names in ({"umask"}, {"fmask", "dmask"}) and all(mask.endswith("77") for mask in masks)


def _gives_away(option: str) -> bool:
    foreign = option.startswith("uid=") and option not in _OWNED_BY_ROOT
    return foreign or option in _MOUNTED_BY_ANYONE


def _restricted(line: str) -> str:
    if not _is_boot_mount(line):
        return line
    fields = line.split()
    options = fields[_OPTIONS_FIELD].split(",")
    masks = [option for option in options if option.startswith(_MASK_OPTION_PREFIXES)]
    given_away = [option for option in options if _gives_away(option)]
    if _keeps_others_out(masks) and not given_away:
        return line
    kept = [option for option in options if option not in (*masks, *given_away)]
    fields[_OPTIONS_FIELD] = ",".join([*kept, *BOOT_MASK_OPTIONS])
    return "  ".join(fields)


def _restricted_text(text: str) -> str:
    return "\n".join(_restricted(line) for line in text.split("\n"))


def restrict_boot_mount(fstab_path: Path) -> None:
    text = fsutil.read_exact(fstab_path)
    if not any(_is_boot_mount(line) for line in text.splitlines()):
        ui.warning(f"{fstab_path} mounts no vfat /boot partition; nothing to restrict.")
        return
    ui.info(f"Restricting the boot partition mount to root in {fstab_path}...")
    fsutil.write_exact(fstab_path, _restricted_text(text))


def private_config(backend: InitramfsBackend, root: Path) -> dict[Path, str]:
    fstab = root / FSTAB_PATH
    fsutil.refuse_symlinks(root, fstab)
    mounts = {fstab: _restricted_text(fsutil.read_exact(fstab))} if fstab.is_file() else {}
    return {**mounts, **backend.private_image_config(root)}


def open_images(root: Path, boot_mount: Path) -> list[Path]:
    folder = root / "boot"
    if boot_mount == folder:
        return []
    fsutil.refuse_symlinks(root, folder)
    found = [path for path in sorted(folder.glob("initrd.img*")) if not path.is_symlink()]
    return [path for path in found if path.is_file() and path.stat().st_mode & _OTHERS]


def _rotation_flags(backend: InitramfsBackend, root: Path) -> list[str]:
    shared = ["--rotate-system-host-keys"] if backend.shared_host_key_paths() else []
    onion = ["--rotate-onion"] if backend.tor_boot_enabled(root) else []
    return ["--rotate-host-keys", *shared, *onion]


def close(backend: InitramfsBackend, root: Path, boot_mount: Path) -> None:
    changed = {
        path: text
        for path, text in private_config(backend, root).items()
        if fsutil.read_exact(path) != text
    }
    for path, text in changed.items():
        ui.info(f"Closing the initramfs to other accounts in {path}...")
        fsutil.write_exact(path, text)
    images = open_images(root, boot_mount)
    for path in images:
        path.chmod(0o600)
    if changed or images:
        ui.warning(
            "Until now every account on this system could read the keys of its remote unlock. "
            "The new rights count from its next start. After that, replace the keys: run "
            f"boot-update with {' '.join(_rotation_flags(backend, root))}."
        )
