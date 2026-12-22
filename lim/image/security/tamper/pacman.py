import os
import signal
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from types import FrameType

from lim.core.errors import LimError
from lim.image.security.tamper import command
from lim.image.security.tamper.records import Package
from lim.image.security.tamper.settings import under
from lim.image.security.tang.hashes import sha256_file

PRINT_FORMAT = "%n\t%v\t%f"
DATABASE_LOCK = Path("/var/lib/pacman/db.lck")
SESSION_ENDINGS = (signal.SIGHUP, signal.SIGTERM)


def _cache_dirs(root: Path) -> tuple[Path, ...]:
    text = command.output(command.in_image(root, ["pacman-conf", "CacheDir"]), b"").decode()
    return tuple(Path(line.strip()) for line in text.splitlines() if line.strip())


def _resolve(root: Path, name: str) -> tuple[str, str, str] | None:
    argv = command.in_image(root, ["pacman", "-Sddp", "--print-format", PRINT_FORMAT, name])
    try:
        text = command.output(argv, b"")
    except LimError as exc:
        print(f"lim: {name} is in no sync database, so it is not recorded: {exc}", file=sys.stderr)
        return None
    rows = [line.split("\t") for line in text.decode().splitlines()]
    own = [row for row in rows if len(row) == len(PRINT_FORMAT.split("\t")) and row[0] == name]
    if len(own) != 1:
        print(f"lim: no sync package is named {name}, so it is not recorded.", file=sys.stderr)
        return None
    return own[0][0], own[0][1], own[0][2]


def _package(
    root: Path, resolved: tuple[str, str, str], caches: tuple[Path, ...]
) -> Package | None:
    name, version, filename = resolved
    for cache in caches:
        archive = cache / filename
        if under(root, archive).is_file():
            return Package(name, version, str(archive), sha256_file(under(root, archive)))
    print(f"lim: {filename} is in no pacman cache, so {name} is not recorded.", file=sys.stderr)
    return None


def targets(root: Path, lines: list[str]) -> tuple[Package, ...]:
    caches = _cache_dirs(root)
    resolved = (_resolve(root, line.strip()) for line in lines if line.strip())
    found = (_package(root, entry, caches) for entry in resolved if entry is not None)
    return tuple(package for package in found if package is not None)


def _verified(root: Path, package: Package) -> bool:
    archive = under(root, Path(package.archive))
    if not archive.is_file() or sha256_file(archive) != package.sha256:
        print(f"lim: {package.archive} no longer has its recorded sha256.", file=sys.stderr)
        return False
    signature = archive.with_name(archive.name + ".sig")
    verify = command.in_image(root, ["pacman-key", "--verify", f"{package.archive}.sig"])
    if not signature.is_file() or not command.succeeds(verify):
        print(f"lim: {package.archive} fails pacman-key --verify.", file=sys.stderr)
        return False
    return True


def verifier(root: Path) -> Callable[[Package], bool]:
    return lambda package: _verified(root, package)


def interrupted(_root: Path) -> bool:
    return False


@contextmanager
def _released_on(endings: tuple[signal.Signals, ...], lock: Path) -> Iterator[None]:
    def release(number: int, _frame: FrameType | None) -> None:
        lock.unlink(missing_ok=True)
        signal.signal(number, signal.SIG_DFL)
        os.kill(os.getpid(), number)

    previous = {number: signal.signal(number, release) for number in endings}
    try:
        yield
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


@contextmanager
def exclusive(root: Path) -> Iterator[None]:
    path = under(root, DATABASE_LOCK)
    if not path.parent.is_dir():
        yield
        return
    try:
        path.touch(mode=0o000, exist_ok=False)
    except FileExistsError as exc:
        raise LimError(
            f"A package transaction holds {path}, or left it behind; the boot-update takes over "
            "no boot file hash beside it. Run it again when pacman has ended, or remove the "
            "lock when no pacman runs."
        ) from exc
    try:
        with _released_on(SESSION_ENDINGS, path):
            yield
    finally:
        path.unlink(missing_ok=True)


def shipped(root: Path, package: Package, boot_dir: Path) -> set[tuple[str, str]]:
    argv = command.in_image(root, ["bsdtar", "-cf", "-", f"@{package.archive}"])
    return command.boot_files(argv, PurePosixPath(boot_dir))
