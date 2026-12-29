from dataclasses import dataclass
from pathlib import Path

from lim.core import fsutil, ui
from lim.core.errors import LimError
from lim.image.initramfs.base import InitramfsBackend
from lim.image.initramfs.update.options import CHECK_OUTDATED, BootUpdateOptions
from lim.image.security import boot_rights, hostkeys, publickey
from lim.image.security.tang import hashes
from lim.storage import tables

CURRENT = "current"
CHANGED = "changed"
MISSING = "missing"


@dataclass(frozen=True)
class DesiredFile:
    target: Path
    content: bytes


def tor_enabled(backend: InitramfsBackend, root: Path) -> bool:
    return backend.tor_boot_enabled(root)


def merged_keys(existing: str, new_keys: list[str], *, replace: bool) -> str:
    lines = [] if replace else [line for line in existing.splitlines() if line.strip()]
    for line in (line for key in new_keys for line in key.splitlines()):
        if line.strip() and line not in lines:
            lines.append(line)
    return "".join(f"{line}\n" for line in lines)


def _read(root: Path, path: Path) -> bytes | None:
    fsutil.refuse_symlinks(root, path)
    return path.read_bytes() if path.is_file() else None


def refuse_unusable_keys(paths: tuple[Path, ...]) -> None:
    for path in paths:
        missing = None if path.is_file() else f"Authorized key {path} does not exist."
        if problem := missing or hostkeys.path_problem(path):
            raise LimError(problem)
        if not publickey.unlocks_a_disk(public_key(path)):
            raise LimError(publickey.why_no_unlock(path))


def public_key(path: Path) -> str:
    try:
        text = path.read_text()
    except (OSError, UnicodeDecodeError) as exc:
        raise LimError(f"Authorized key {path} is no readable text file: {exc}") from exc
    if "PRIVATE KEY" in text:
        raise LimError(f"{path} holds a private key; pass its .pub file.")
    return text


def authorized_keys_content(
    backend: InitramfsBackend, root: Path, options: BootUpdateOptions
) -> bytes | None:
    existing = _read(root, backend.authorized_keys_path(root))
    if not options.authorized_keys:
        return existing
    new_keys = [public_key(path) for path in options.authorized_keys]
    merged = merged_keys(
        (existing or b"").decode(), new_keys, replace=options.replace_authorized_keys
    )
    return merged.encode()


def desired_files(
    backend: InitramfsBackend, root: Path, options: BootUpdateOptions
) -> list[DesiredFile]:
    desired = []
    if options.add_tor_unlock or tor_enabled(backend, root):
        desired += [
            DesiredFile(target, source.read_bytes())
            for source, target, _ in backend.tor_files(root)
        ]
    desired += [
        DesiredFile(target, text.encode(errors="surrogateescape"))
        for target, text in boot_rights.private_config(backend, root).items()
    ]
    keys = authorized_keys_content(backend, root, options)
    if keys is not None:
        desired.append(DesiredFile(backend.authorized_keys_path(root), keys))
    return desired


def state(root: Path, desired: DesiredFile) -> str:
    installed = _read(root, desired.target)
    if installed is None:
        return MISSING
    return CURRENT if installed == desired.content else CHANGED


def report(
    backend: InitramfsBackend, root: Path, boot_mount: Path, options: BootUpdateOptions
) -> bool:
    states = [
        (desired.target, state(root, desired)) for desired in desired_files(backend, root, options)
    ]
    states += [(image, CHANGED) for image in boot_rights.open_images(root, boot_mount)]
    for target, current in states:
        ui.info(f"{current:<8} /{hashes.escaped(str(target.relative_to(root)))}")
    return all(current == CURRENT for _, current in states)


def end_check(name: str, *, current: bool) -> None:
    if current:
        ui.success(f"The boot side of {name} is current.")
        return
    ui.info(
        f"The boot side of {name} needs an update, see the lines above. lim wrote nothing. "
        "To update it, run the same command without --check."
    )
    raise SystemExit(CHECK_OUTDATED)


def write_authorized_keys(
    backend: InitramfsBackend, root: Path, options: BootUpdateOptions
) -> None:
    path = backend.authorized_keys_path(root)
    content = authorized_keys_content(backend, root, options)
    ui.info(f"Writing the unlock keys to {path}...")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tables.replace_file(path, content)
    path.chmod(0o600)
