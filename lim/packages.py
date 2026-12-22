import functools
from pathlib import Path

from lim import config
from lim.core import runner, ui
from lim.core.errors import LimError
from lim.image import session as image_session

PACMAN_DISTRIBUTIONS = ("arch", "manjaro")
APT_DISTRIBUTIONS = ("moode", "retropie", "raspios")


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


def install_packages(distribution: str, root_mount_path: Path, package_names: str) -> None:
    ui.info(f"Installing {package_names}...")
    names = package_names.split()
    if distribution in PACMAN_DISTRIBUTIONS:
        image_session.chroot_run(
            root_mount_path, ["pacman", "--noconfirm", "-Sy", "--needed", *names]
        )
    elif distribution in APT_DISTRIBUTIONS:
        refresh_apt_lists(root_mount_path)
        image_session.chroot_run(
            root_mount_path,
            ["DEBIAN_FRONTEND=noninteractive", "apt-get", "install", "-y", *names],
        )
    else:
        raise LimError("Package manager not supported.")
