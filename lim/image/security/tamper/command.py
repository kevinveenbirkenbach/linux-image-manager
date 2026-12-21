import hashlib
import subprocess
import tarfile
from pathlib import Path, PurePosixPath
from typing import IO

from lim.core.errors import LimError

CHUNK_BYTES = 1 << 20
IMAGE_ROOT = Path("/")


def in_image(root: Path, argv: list[str]) -> list[str]:
    if root == IMAGE_ROOT:
        return argv
    return ["chroot", str(root), *argv]


def output(argv: list[str], stdin: bytes) -> bytes:
    try:
        completed = subprocess.run(argv, input=stdin, capture_output=True, check=False)
    except OSError as exc:
        raise LimError(f"{argv[0]} cannot run: {exc}") from exc
    if completed.returncode != 0:
        detail = completed.stderr.decode(errors="replace").strip()
        raise LimError(f"{' '.join(argv)} exited with {completed.returncode}: {detail}")
    return completed.stdout


def succeeds(argv: list[str]) -> bool:
    try:
        completed = subprocess.run(argv, capture_output=True, check=False)
    except OSError:
        return False
    return completed.returncode == 0


def _relative(member: tarfile.TarInfo, boot_dir: PurePosixPath) -> str | None:
    path = PurePosixPath("/") / member.name.removeprefix("./")
    if not member.isfile() or boot_dir not in path.parents:
        return None
    return path.relative_to(boot_dir).as_posix()


def _digest(archive: tarfile.TarFile, member: tarfile.TarInfo) -> str:
    stream = archive.extractfile(member)
    if stream is None:
        raise LimError(f"Archive member {member.name} has no content.")
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(CHUNK_BYTES), b""):
        digest.update(chunk)
    return digest.hexdigest()


def _members(stream: IO[bytes], boot_dir: PurePosixPath) -> set[tuple[str, str]]:
    found = set()
    with tarfile.open(fileobj=stream, mode="r|") as archive:
        for member in archive:
            relative = _relative(member, boot_dir)
            if relative is not None:
                found.add((relative, _digest(archive, member)))
    stream.read()
    return found


def boot_files(argv: list[str], boot_dir: PurePosixPath) -> set[tuple[str, str]]:
    try:
        with subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
            found = _members(process.stdout, boot_dir)
    except (OSError, tarfile.TarError) as exc:
        raise LimError(f"{' '.join(argv)} gave no readable tar stream: {exc}") from exc
    if process.returncode != 0:
        raise LimError(f"{' '.join(argv)} exited with {process.returncode}.")
    return found
