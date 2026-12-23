import contextlib
import functools
import shutil
from collections.abc import Iterator
from pathlib import Path

from lim import config
from lim.core import fsutil, runner, ui
from lim.core.errors import LimError
from lim.image import session as image_session

PACMAN_DISTRIBUTIONS = ("arch", "manjaro")
APT_DISTRIBUTIONS = ("moode", "retropie", "raspios")
_DEFERRED_BUILDS = "run/lim-deferred-initramfs"
_DPKG_PATH = "/usr/sbin:/usr/bin:/sbin:/bin"
_deferring_roots: set[Path] = set()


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


def install_packages(distribution: str, root_mount_path: Path, package_names: str) -> None:
    ui.info(f"Installing {package_names}...")
    names = package_names.split()
    if distribution in PACMAN_DISTRIBUTIONS:
        image_session.chroot_run(
            root_mount_path, ["pacman", "--noconfirm", "-Sy", "--needed", *names]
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
