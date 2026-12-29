import contextlib
import functools
import shutil
from collections.abc import Iterator
from pathlib import Path

from lim import config
from lim.core import fsutil, runner, system, ui
from lim.core.errors import LimError
from lim.image import crossarch
from lim.image import session as image_session

PACMAN_DISTRIBUTIONS = ("arch", "manjaro")
APT_DISTRIBUTIONS = ("moode", "retropie", "raspios")
_DEFERRED_BUILDS = "run/lim-deferred-initramfs"
_DPKG_PATH = "/usr/sbin:/usr/bin:/sbin:/bin"
_deferring_roots: set[Path] = set()
RUNNING_SYSTEM = Path("/")
NO_SANDBOX = "--disable-sandbox"
NO_FILESYSTEM_SANDBOX = "--disable-sandbox-filesystem"


def get_packages(*collections: str) -> list[str]:
    names: list[str] = []
    for collection in collections:
        path = config.PACKAGE_PATH / f"{collection}.txt"
        if not path.is_file():
            raise LimError(f"Package collection {path} does not exist.")
        for line in path.read_text().splitlines():
            name = line.split("#", 1)[0].strip()
            if name:
                names.append(name)
    return names


def package_installed(distribution: str, root_mount_path: Path, name: str) -> bool:
    chroot = ["chroot", str(root_mount_path)]
    if distribution in PACMAN_DISTRIBUTIONS:
        query = [*chroot, "pacman", "-Qq", name]
        return runner.output(query, sudo=True, check=False) == name
    if distribution in APT_DISTRIBUTIONS:
        query = [*chroot, "dpkg-query", "-W", "-f=${db:Status-Status}", name]
        return runner.output(query, sudo=True, check=False) == "installed"
    raise LimError("Package manager not supported.")


@functools.cache
def refresh_apt_lists(root_mount_path: Path) -> None:
    image_session.chroot_run(root_mount_path, ["apt-get", "update"])


@contextlib.contextmanager
def deferred_initramfs_builds(root_mount_path: Path) -> Iterator[None]:
    folder = root_mount_path / _DEFERRED_BUILDS
    fsutil.refuse_symlinks(root_mount_path, folder)
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    (folder / "update-initramfs").symlink_to("/usr/bin/true")
    _deferring_roots.add(root_mount_path)
    try:
        yield
    finally:
        _deferring_roots.discard(root_mount_path)
        shutil.rmtree(folder)


def _dpkg_options(root_mount_path: Path) -> list[str]:
    if root_mount_path in _deferring_roots:
        return ["-o", f"DPkg::Path=/{_DEFERRED_BUILDS}:{_DPKG_PATH}"]
    return []


def populate_pacman_keys(distribution: str, root_mount_path: Path) -> None:
    if distribution not in PACMAN_DISTRIBUTIONS:
        return
    ui.info("Setting up the package signing keys...")
    image_session.chroot_run(root_mount_path, ["pacman-key", "--init"])
    image_session.chroot_run(root_mount_path, ["pacman-key", "--populate", "archlinuxarm"])


def _failing_sandbox(root_mount_path: Path) -> tuple[str, ...]:
    if root_mount_path != RUNNING_SYSTEM and not crossarch.runs_natively(
        crossarch.image_architecture(root_mount_path)
    ):
        return (NO_SANDBOX,)
    return () if system.kernel_has_landlock() else (NO_FILESYSTEM_SANDBOX, NO_SANDBOX)


def _pacman_takes(root_mount_path: Path, flag: str) -> bool:
    probe = image_session.in_chroot(root_mount_path, ["pacman", flag, "-V"])
    return runner.succeeds(probe, sudo=True)


def pacman_argv(root_mount_path: Path) -> list[str]:
    argv = ["pacman", "--noconfirm"]
    if not _pacman_takes(root_mount_path, NO_SANDBOX):
        return argv
    failing = _failing_sandbox(root_mount_path)
    flag = next((flag for flag in failing if _pacman_takes(root_mount_path, flag)), None)
    if flag is None:
        return argv
    ui.warning(
        "pacman's download sandbox does not work here, because the image runs under qemu or "
        f"this kernel has no Landlock: pacman gets {flag}. It still checks the signature of "
        "every package."
    )
    return [*argv, flag]


def update_pacman_system(root_mount_path: Path) -> None:
    ui.info("Updating the system...")
    image_session.chroot_run(root_mount_path, [*pacman_argv(root_mount_path), "-Syyu"])


def install_packages(distribution: str, root_mount_path: Path, package_names: str) -> None:
    ui.info(f"Installing {package_names}...")
    names = package_names.split()
    if distribution in PACMAN_DISTRIBUTIONS:
        image_session.chroot_run(
            root_mount_path, [*pacman_argv(root_mount_path), "-Sy", "--needed", *names]
        )
    elif distribution in APT_DISTRIBUTIONS:
        refresh_apt_lists(root_mount_path)
        options = _dpkg_options(root_mount_path)
        image_session.chroot_run(
            root_mount_path,
            ["DEBIAN_FRONTEND=noninteractive", "apt-get", "install", *options, "-y", *names],
        )
    else:
        raise LimError("Package manager not supported.")
