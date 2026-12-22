import fcntl
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

from lim.core.errors import LimError
from lim.image.security.tamper import aptchain, command
from lim.image.security.tamper.records import Package
from lim.image.security.tamper.settings import under
from lim.image.security.tang.hashes import sha256_file

SHOW_FORMAT = "${Package}\t${Version}\n"
DPKG_ADMIN_DIR = Path("/var/lib/dpkg")
STATE_FORMAT = "${db:Status-Eflag}\t${db:Status-Status}\n"
SETTLED = {("ok", "installed"), ("ok", "config-files"), ("ok", "not-installed")}
FRONTEND_LOCK = DPKG_ADMIN_DIR / "lock-frontend"


def _package(root: Path, line: str) -> Package:
    archive = under(root, Path(line))
    argv = command.in_image(root, ["dpkg-deb", "--show", f"--showformat={SHOW_FORMAT}", line])
    text = command.output(argv, b"")
    fields = text.decode().strip().split("\t")
    if len(fields) != len(("name", "version")):
        raise LimError(f"dpkg-deb printed {text!r} for {line}; expected name and version.")
    return Package(fields[0], fields[1], line, sha256_file(archive))


def targets(root: Path, lines: list[str]) -> tuple[Package, ...]:
    archives = (line.strip() for line in lines)
    return tuple(_package(root, line) for line in archives if line.endswith(".deb"))


def _verified(root: Path, package: Package, signed: set[tuple[str, str, str]]) -> bool:
    archive = under(root, Path(package.archive))
    if not archive.is_file() or sha256_file(archive) != package.sha256:
        print(f"lim: {package.archive} no longer has its recorded sha256.", file=sys.stderr)
        return False
    if (package.name, package.version, package.sha256) not in signed:
        print(
            f"lim: {package.archive} is in no Packages index that a signed InRelease lists.",
            file=sys.stderr,
        )
        return False
    return True


def verifier(root: Path) -> Callable[[Package], bool]:
    signed: list[set[tuple[str, str, str]]] = []

    def verify(package: Package) -> bool:
        if not signed:
            signed.append(aptchain.signed_packages(root))
        return _verified(root, package, signed[0])

    return verify


def interrupted(root: Path) -> bool:
    query = ["dpkg-query", f"--admindir={DPKG_ADMIN_DIR}", "-W", f"--showformat={STATE_FORMAT}"]
    argv = command.in_image(root, query)
    states = {tuple(line.split("\t")) for line in command.output(argv, b"").decode().splitlines()}
    return not states <= SETTLED


@contextmanager
def exclusive(root: Path) -> Iterator[None]:
    path = under(root, FRONTEND_LOCK)
    if not path.parent.is_dir():
        yield
        return
    with path.open("a+b") as lock:
        try:
            fcntl.lockf(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise LimError(
                f"A package transaction holds {path}; the boot-update takes over no boot file "
                "hash beside it. Run it again when apt or dpkg has ended."
            ) from exc
        yield


def shipped(root: Path, package: Package, boot_dir: Path) -> set[tuple[str, str]]:
    argv = command.in_image(root, ["dpkg-deb", "--fsys-tarfile", package.archive])
    return command.boot_files(argv, PurePosixPath(boot_dir))
