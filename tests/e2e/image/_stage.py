import contextlib
import hashlib
import os
import pwd
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import yaml

from lim import config
from tests.e2e._dialog import MAIN_PATH, Outcome, Step, run_lim
from tests.e2e.fixtures import account
from tests.e2e.image import _blockdev
from tests.e2e.image.source import _artifacts
from tests.e2e.image.source._mirror import Mirror
from tests.e2e.image.source._signing import GpgHome, SigningKey, lim_home

PREFIX = "lim-e2e-"
ARCH_RPI_VERSION = "4"
MANJARO_RELEASE = "25"
RASPIOS_VARIANT = "lite64"
RETROPIE_VERSION = "4"
LUKS_MEMORY_COST = "32000"


def lim_env(gnupg: Path) -> dict[str, str]:
    return {
        "PATH": os.environ["PATH"],
        "HOME": pwd.getpwuid(os.geteuid()).pw_dir,
        "GNUPGHOME": str(gnupg),
        "LC_ALL": "C",
        "PYTHONUNBUFFERED": "1",
    }


@dataclass
class World:
    mirror: Mirror
    signer: SigningKey
    lim_gnupg: Path
    workdir: Path
    token: str
    disk_checksum: str

    @property
    def arch_image(self) -> str:
        return f"{PREFIX}{self.token}.tar.gz"

    @property
    def disk_image(self) -> str:
        return f"{PREFIX}{self.token}.img.xz"

    def publish_key(self) -> None:
        self.mirror.keys[self.signer.fingerprint.upper()] = self.signer.armored()

    def publish_arch(self, signed: bytes, served: bytes, signer: SigningKey) -> None:
        artifact = self.workdir / self.arch_image
        signature = self.workdir / f"{self.arch_image}.sig"
        artifact.write_bytes(signed)
        signer.sign(artifact, signature)
        self.mirror.files[self.arch_image] = served
        self.mirror.files[signature.name] = signature.read_bytes()

    def publish_disk(self, served: bytes, pinned: bytes) -> None:
        self.mirror.files[self.disk_image] = served
        self.disk_checksum = hashlib.sha256(pinned).hexdigest()

    def catalog(self) -> Path:
        entries = yaml.safe_load(config.CATALOG_PATH.read_text())
        entries["arch_download_url"] = self.mirror.url
        entries["keyserver"] = self.mirror.keyserver
        entries["arch_rpi_images"][ARCH_RPI_VERSION] = {
            **entries["arch_rpi_images"][ARCH_RPI_VERSION],
            "image": self.arch_image,
            "luks_memory_cost": LUKS_MEMORY_COST,
            "signing_key_fingerprint": self.signer.fingerprint,
        }
        entries["manjaro_gnome_releases"][MANJARO_RELEASE] = {
            "url": self.mirror.url,
            "image": self.disk_image,
            "checksum": self.disk_checksum,
        }
        entries["raspios_images"][RASPIOS_VARIANT] = {
            **entries["raspios_images"][RASPIOS_VARIANT],
            "source_url": f"{self.mirror.url}{self.disk_image}",
            "image": self.disk_image,
            "sha256": self.disk_checksum,
            "luks_memory_cost": LUKS_MEMORY_COST,
        }
        entries["retropie_images"][RETROPIE_VERSION]["architecture"] = "aarch64"
        path = self.workdir / "catalog.yml"
        path.write_text(yaml.safe_dump(entries))
        return path

    def pins(self) -> Path:
        entries = yaml.safe_load(config.PINS_PATH.read_text())
        for image in entries["retropie"]["images"].values():
            image.update(image=self.disk_image, sha256=self.disk_checksum)
        path = self.workdir / "pins.yml"
        path.write_text(yaml.safe_dump(entries))
        return path

    def lim_arguments(self, command: list[str]) -> list[str]:
        path = self.catalog()
        return [
            *command,
            "--auto-confirm",
            "--catalog",
            str(path),
            "--catalog-sha256",
            hashlib.sha256(path.read_bytes()).hexdigest(),
        ]

    def lim_env(self) -> dict[str, str]:
        return lim_env(self.lim_gnupg)

    def converse(self, command: list[str], steps: list[Step], timeout: float) -> Outcome:
        return run_lim(
            self.lim_arguments(command),
            main_path=MAIN_PATH,
            steps=steps,
            env=self.lim_env(),
            timeout=timeout,
        )

    def converse_throwaway(self, command: list[str], steps: list[Step], timeout: float) -> Outcome:
        with account.throwaway() as user:
            return account.run_lim_as(
                user, self.lim_arguments(command), steps=steps, env=self.lim_env(), timeout=timeout
            )

    def downloaded(self) -> list[str]:
        return [path.lstrip("/") for path in self.mirror.requests if path.startswith(f"/{PREFIX}")]


@contextlib.contextmanager
def signing_key(name: str) -> Iterator[SigningKey]:
    home = GpgHome(f"lim-{name}-")
    try:
        yield SigningKey(home, f"lim e2e {name} <{name}@lim.invalid>")
    finally:
        home.close()


@contextlib.contextmanager
def opened_world(signer: SigningKey, workdir: Path) -> Iterator[World]:
    lim_gnupg = lim_home()
    mirror = Mirror()
    mirror.start()
    try:
        world = World(
            mirror,
            signer,
            lim_gnupg.path,
            workdir,
            uuid.uuid4().hex[:12],
            hashlib.sha256(b"").hexdigest(),
        )
        world.publish_key()
        yield world
    finally:
        mirror.stop()
        lim_gnupg.close()


def publish_rootfs(world: World, folder: Path, tools: list[Path]) -> None:
    path = folder / "rootfs.tar.gz"
    tarball = _artifacts.rootfs_tarball(path, _artifacts.static_busybox(), tools).read_bytes()
    world.publish_arch(tarball, tarball, world.signer)


@contextlib.contextmanager
def image_cache() -> Iterator[Path]:
    folder = Path(pwd.getpwnam("root").pw_dir) / "Software/Images"
    created = [path for path in (folder.parent, folder) if not path.exists()]
    try:
        yield folder
    finally:
        for leftover in sorted(folder.glob(f"{PREFIX}*")):
            _blockdev.detach_backed_by(leftover)
            leftover.unlink()
        for path in reversed(created):
            with contextlib.suppress(OSError):
                path.rmdir()
