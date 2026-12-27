from pathlib import Path

from lim.core import fsutil, ui
from lim.image.initramfs import old_keys
from lim.image.initramfs.base import InitramfsBackend
from lim.storage import tables

FSTAB_PATH = "etc/fstab"
BOOT_MASK_OPTIONS = ("fmask=0177", "dmask=0077")
_MASK_OPTION_PREFIXES = ("umask=", "fmask=", "dmask=")
_OWNED_BY_ROOT = ("uid=0", "uid=root")
_MOUNTED_BY_ANYONE = ("user", "users")
_MOUNTED_BY_THE_DEVICE_OWNER = ("owner", "group")
_OPTIONS_FIELD = 3


def _is_boot_mount(line: str) -> bool:
    fields = line.split()
    return (
        not line.lstrip().startswith("#")
        and len(fields) > _OPTIONS_FIELD
        and fsutil.is_vfat_boot_entry(fields)
    )


def _mount_options(line: str) -> list[str]:
    return line.split()[_OPTIONS_FIELD].split(",") if _is_boot_mount(line) else []


def _is_mask(option: str) -> bool:
    return option.startswith(_MASK_OPTION_PREFIXES)


def _masks_keep_others_out(options: list[str]) -> bool:
    masks = [option for option in options if _is_mask(option)]
    names = {mask.partition("=")[0] for mask in masks}
    return names in ({"umask"}, {"fmask", "dmask"}) and all(mask.endswith("77") for mask in masks)


def _gives_away(option: str) -> bool:
    foreign = option.startswith("uid=") and option not in _OWNED_BY_ROOT
    return foreign or option in _MOUNTED_BY_ANYONE


def _is_open(options: list[str]) -> bool:
    return not _masks_keep_others_out(options) or any(map(_gives_away, options))


def _restricted(line: str) -> str:
    options = _mount_options(line)
    surplus = set(options).intersection(_MOUNTED_BY_THE_DEVICE_OWNER)
    if not options or not (surplus or _is_open(options)):
        return line
    dropped = {*surplus, *filter(_is_mask, options), *filter(_gives_away, options)}
    kept = [option for option in options if option not in dropped]
    fields = line.split()
    fields[_OPTIONS_FIELD] = ",".join([*kept, *BOOT_MASK_OPTIONS])
    return "  ".join(fields)


def _restricted_text(text: str) -> str:
    return "\n".join(_restricted(line) for line in text.split("\n"))


def _replace(path: Path, text: str) -> None:
    tables.replace_file(path, text.encode(errors="surrogateescape"))


def restrict_boot_mount(fstab_path: Path) -> None:
    text = fsutil.read_exact(fstab_path)
    if not any(_is_boot_mount(line) for line in text.splitlines()):
        ui.warning(f"{fstab_path} mounts no vfat /boot partition; nothing to restrict.")
        return
    ui.info(f"Restricting the boot partition mount to root in {fstab_path}...")
    _replace(fstab_path, _restricted_text(text))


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
    return [path for path in found if path.is_file() and path.stat().st_mode & old_keys.OTHERS]


def boot_mounts(root: Path) -> list[list[str]]:
    fstab = root / FSTAB_PATH
    lines = fsutil.read_exact(fstab).split("\n") if fstab.is_file() else []
    return [options for line in lines if (options := _mount_options(line))]


def _are_open(backend: InitramfsBackend, root: Path, boot_mount: Path) -> bool:
    settings = backend.private_image_config(root)
    return (
        any(map(_is_open, boot_mounts(root)))
        or any(fsutil.read_exact(path) != text for path, text in settings.items())
        or bool(open_images(root, boot_mount))
    )


def close(backend: InitramfsBackend, root: Path, boot_mount: Path) -> None:
    changed = {
        path: text
        for path, text in private_config(backend, root).items()
        if fsutil.read_exact(path) != text
    }
    if _are_open(backend, root, boot_mount):
        old_keys.note(backend, root)
    for path, text in changed.items():
        ui.info(f"Closing the initramfs to other accounts in {path}...")
        _replace(path, text)
    for path in open_images(root, boot_mount):
        path.chmod(0o600)
