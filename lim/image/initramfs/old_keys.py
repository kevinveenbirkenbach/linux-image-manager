import os
from pathlib import Path

from lim.core import fsutil, ui
from lim.image.initramfs.base import InitramfsBackend
from lim.image.initramfs.keygen import ONION_STAGING_DIR
from lim.image.security.tang import hashes
from lim.storage import tables

NOTED = "etc/lim/readable-keys.sha256"
ONION_KEYS = (f"{ONION_STAGING_DIR}/hs_ed25519_secret_key",)
OTHERS = 0o077


def _real(path: Path) -> Path:
    return Path(os.path.realpath(path))


def _files(root: Path, names: tuple[str, ...]) -> list[Path]:
    system = _real(root)
    found = [_real(root / name) for name in names]
    return [path for path in found if path.is_relative_to(system) and path.is_file()]


def _noted(root: Path) -> str:
    return "".join(fsutil.read_exact(path) for path in _files(root, (NOTED,)))


def note(backend: InitramfsBackend, root: Path) -> None:
    path = root / NOTED
    fsutil.refuse_symlinks(root, path)
    path.parent.mkdir(parents=True, exist_ok=True)
    readable = _files(root, (*backend.host_key_paths(), *ONION_KEYS))
    found = {str(file.relative_to(_real(root))): hashes.sha256_file(file) for file in readable}
    lines = {*_noted(root).splitlines(), *hashes.render(found).splitlines()}
    text = "".join(f"{line}\n" for line in sorted(lines))
    tables.replace_file(path, text.encode(errors="surrogateescape"))


def note_while_open(backend: InitramfsBackend, root: Path, boot: Path) -> None:
    owner = root.stat().st_uid
    images = [image.stat() for image in backend.initramfs_images(root, boot)]
    if any(image.st_mode & OTHERS or image.st_uid != owner for image in images):
        note(backend, root)


def _replacing_flags(backend: InitramfsBackend, root: Path) -> list[str]:
    noted = _noted(root)

    def in_use(names: tuple[str, ...]) -> bool:
        return any(hashes.sha256_file(path) in noted for path in _files(root, names))

    flags = []
    if in_use(backend.host_key_paths()):
        flags.append("--rotate-host-keys")
        if backend.shared_host_key_paths():
            flags.append("--rotate-system-host-keys")
    if backend.tor_boot_enabled(root) and in_use(ONION_KEYS):
        flags.append("--rotate-onion")
    return flags


def advise(backend: InitramfsBackend, root: Path) -> None:
    flags = _replacing_flags(backend, root)
    if flags:
        ui.warning(
            "Until lim closed the boot files, every account on this system could read the keys of "
            "its remote unlock, and they are still in use. The closed rights count from the first "
            "start after the update that closed them. After that start, replace the keys: run "
            f"boot-update with {' '.join(flags)}."
        )
