import tempfile
from pathlib import Path

import lim
from lim import config
from lim.core import fsutil, runner, ui
from lim.core.errors import LimError
from lim.image.initramfs.base import InitramfsBackend
from lim.image.initramfs.transport import Placement
from lim.image.security.tamper import settings as tamper_settings
from lim.image.security.tang import boot_files, hashes

LIM_SOURCE = Path(lim.__file__).parent
HOOK_SOURCE = config.CONFIGURATION_PATH / "tamper"
MODULE_DIR = Path("usr/lib/lim")
ENTRY = "tamper-hook.py"
TAMPER_PACKAGE = "image/security/tamper"
DEPENDENCIES = (
    "__init__.py",
    "core/__init__.py",
    "core/errors.py",
    "image/__init__.py",
    "image/security/__init__.py",
    "image/security/tang/__init__.py",
    "image/security/tang/hashes.py",
)
PACKAGE_MANAGERS = {"raspios": "apt", "arch": "pacman"}
HOOK_FILES = {
    "apt": (("apt/80lim-tamper", "etc/apt/apt.conf.d/80lim-tamper"),),
    "pacman": (
        ("pacman/pre.hook", "etc/pacman.d/hooks/00-lim-tamper-pre.hook"),
        ("pacman/post.hook", "etc/pacman.d/hooks/99-lim-tamper-post.hook"),
    ),
}
BOOT_UNIT = "lim-boot-check.service"
UNIT_DIR = Path("etc/systemd/system")
WANTS_DIR = UNIT_DIR / "multi-user.target.wants"


def package_manager(backend: InitramfsBackend) -> str:
    family = backend.package_family()
    if family not in PACKAGE_MANAGERS:
        raise LimError(f"No package hook for the package family {family!r}.")
    return PACKAGE_MANAGERS[family]


def module_placements(root: Path) -> tuple[Placement, ...]:
    target = root / MODULE_DIR / "lim"
    tamper = sorted(
        path.relative_to(LIM_SOURCE).as_posix()
        for path in (LIM_SOURCE / TAMPER_PACKAGE).glob("*.py")
        if path.name != "entry.py"
    )
    modules = (
        (LIM_SOURCE / relative, target / relative, "0644") for relative in (*DEPENDENCIES, *tamper)
    )
    entry = (LIM_SOURCE / TAMPER_PACKAGE / "entry.py", root / MODULE_DIR / ENTRY, "0755")
    return (*modules, entry)


def hook_placements(root: Path, manager: str) -> tuple[Placement, ...]:
    return tuple(
        (HOOK_SOURCE / source, root / target, "0644") for source, target in HOOK_FILES[manager]
    )


def unit_placement(root: Path) -> Placement:
    return (HOOK_SOURCE / "systemd" / BOOT_UNIT, root / UNIT_DIR / BOOT_UNIT, "0644")


def written_paths(backend: InitramfsBackend) -> tuple[str, ...]:
    hooks = (target for _, target in HOOK_FILES[package_manager(backend)])
    units = ((UNIT_DIR / BOOT_UNIT).as_posix(), (WANTS_DIR / BOOT_UNIT).as_posix())
    return (MODULE_DIR.as_posix(), *hooks, *units)


def enable_boot_unit(root: Path) -> None:
    wants = root / WANTS_DIR
    fsutil.refuse_symlinks(root, wants)
    runner.run(["install", "-d", "-m", "0755", str(wants)], sudo=True)
    runner.run(["ln", "-sfn", f"../{BOOT_UNIT}", str(wants / BOOT_UNIT)], sudo=True)


def install(backend: InitramfsBackend, root: Path) -> None:
    manager = package_manager(backend)
    boot_dir = fsutil.vfat_boot_mount_point(root / "etc/fstab")
    settings = tamper_settings.Settings(boot_dir, manager)
    with tempfile.TemporaryDirectory() as scratch:
        settings_file = Path(scratch) / "tamper.json"
        settings_file.write_text(tamper_settings.render(settings), encoding="utf-8")
        target = tamper_settings.under(root, tamper_settings.SETTINGS_FILE)
        backend.install_files(
            root,
            (
                *module_placements(root),
                *hook_placements(root, manager),
                unit_placement(root),
                (settings_file, target, "0644"),
            ),
        )
    enable_boot_unit(root)
    ui.info(f"Installed the {manager} boot file hash hooks and {BOOT_UNIT} for {boot_dir}.")


def baseline(root: Path, boot_mount_path: Path) -> None:
    boot_files.write_store(root, hashes.hash_boot_dir(boot_mount_path))
    ui.info(f"Recorded the boot file hashes in {tamper_settings.under(root, hashes.HASH_FILE)}.")
