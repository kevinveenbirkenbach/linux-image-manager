import json
import shutil
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from lim.image.initramfs import detect_backend
from lim.image.security import package_hooks
from lim.image.security.tamper import settings, watcher
from lim.image.security.tang import hashes

SCRIPTS = Path(__file__).parent / "scripts"
BUILD_SECONDS = 600
TRANSACTION_SECONDS = 300
KERNEL = "vmlinuz-"
FSTAB = "LABEL=BOOT /boot vfat defaults 0 2\n"
OLDER = b"what an older package brought\n"
INSTALLS = {
    "debian": ("apt-get", "install", "--yes", "--reinstall", "linux-image-{release}"),
    "arch": ("pacman", "-S", "--noconfirm", "{release}"),
}


def _isolated(seconds: int, script: str, *args: str | Path) -> None:
    namespaces = ("unshare", "--mount", "--pid", "--fork", "--kill-child")
    argv = [*namespaces, "bash", SCRIPTS / script, *args]
    subprocess.run(argv, check=True, stdin=subprocess.DEVNULL, timeout=seconds)


@dataclass(frozen=True)
class System:
    root: Path
    install: tuple[str, ...]
    release: str

    @property
    def boot(self) -> Path:
        return self.root / "boot"

    @property
    def kernel(self) -> Path:
        return self.boot / f"{KERNEL}{self.release}"

    @property
    def _reports(self) -> Path:
        return self.root / "var/lib/lim-reports.jsonl"

    def from_packages(self) -> list[Path]:
        return [self.kernel, *detect_backend(self.root).initramfs_images(self.root, self.boot)]

    def watch(self) -> None:
        for path in self.from_packages():
            path.write_bytes(OLDER)
        (self.boot / "config.txt").write_text("set by the owner\n")
        package_hooks.baseline(self.root, self.boot)
        self._reports.unlink(missing_ok=True)

    def install_the_kernel(self) -> None:
        argv = [part.format(release=self.release) for part in self.install]
        _isolated(TRANSACTION_SECONDS, "in-root.sh", self.root, *argv)

    def listed(self) -> dict[str, str]:
        return hashes.read(settings.under(self.root, hashes.HASH_FILE))

    def reported(self) -> list[tuple[str, list[str]]]:
        lines = self._reports.read_text().splitlines() if self._reports.is_file() else []
        reports = map(json.loads, lines)
        return [(report["kind"], report["report"]["paths"]) for report in reports]


def _install_the_hooks(root: Path) -> None:
    (root / "etc/fstab").write_text(FSTAB)
    package_hooks.install(detect_backend(root), root)
    sender = settings.under(root, watcher.SENDER)
    shutil.copyfile(SCRIPTS / "watcher-send", sender)
    sender.chmod(0o755)


@contextmanager
def built(name: str, folder: Path) -> Iterator[System]:
    root = folder / "root"
    try:
        _isolated(BUILD_SECONDS, f"{name}-root.sh", root)
        _install_the_hooks(root)
        (kernel,) = (root / "boot").glob(f"{KERNEL}*")
        yield System(root, INSTALLS[name], kernel.name.removeprefix(KERNEL))
    finally:
        shutil.rmtree(folder)
