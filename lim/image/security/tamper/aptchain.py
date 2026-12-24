import shutil
import sys
import tempfile
from pathlib import Path

from lim.core.errors import LimError
from lim.image.security.tamper import aptkeys, command
from lim.image.security.tamper.settings import under
from lim.image.security.tang.hashes import sha256_file

LISTS_DIR = Path("/var/lib/apt/lists")
STANZA_FIELDS = ("Package", "Version", "SHA256")


def _gpgv_text(release: Path, trusted: tuple[Path, ...], home: Path) -> str:
    argv = ["gpgv", "--homedir", str(home), "--output", "-"]
    argv += [part for keyring in trusted for part in ("--keyring", str(keyring))]
    return command.output([*argv, str(release)], b"").decode()


def _sqv_text(release: Path, trusted: tuple[Path, ...], home: Path) -> str:
    failures: list[str] = []
    for keyring in trusted:
        covered = home / f"{len(failures)}_{release.name}"
        argv = ["sqv", "--output", str(covered), "--keyring", str(keyring)]
        try:
            command.output([*argv, "--cleartext", str(release)], b"")
        except LimError as exc:
            failures.append(str(exc))
        else:
            return covered.read_bytes().decode()
    raise LimError("; ".join(failures))


VERIFIERS = {"gpgv": _gpgv_text, "sqv": _sqv_text}


def _verifier() -> str | None:
    return next((tool for tool in VERIFIERS if shutil.which(tool)), None)


def _signed_content(tool: str, release: Path, trusted: tuple[Path, ...], home: Path) -> str | None:
    if not trusted:
        print(f"lim: {release.name} has no readable keyring to check it with.", file=sys.stderr)
        return None
    try:
        return VERIFIERS[tool](release, trusted, home)
    except LimError as exc:
        print(f"lim: {release.name} fails its signature check: {exc}", file=sys.stderr)
        return None


def listed_indexes(content: str) -> dict[str, str]:
    listed, in_sha256 = {}, False
    for line in content.splitlines():
        if not line.startswith(" "):
            in_sha256 = line.strip() == "SHA256:"
            continue
        fields = line.split()
        if in_sha256 and len(fields) == len(("digest", "size", "path")):
            listed[fields[2]] = fields[0]
    return listed


def stanzas(text: str) -> set[tuple[str, str, str]]:
    found = set()
    for paragraph in text.split("\n\n"):
        fields = dict(
            line.split(": ", 1)
            for line in paragraph.splitlines()
            if line[:1].strip() and ": " in line
        )
        if all(field in fields for field in STANZA_FIELDS):
            found.add(tuple(fields[field].strip() for field in STANZA_FIELDS))
    return found


def _verified_indexes(lists: Path, release: Path, content: str) -> tuple[Path, ...]:
    prefix = release.name.removesuffix("InRelease")
    indexes = (
        (lists / (prefix + path.replace("/", "_")), digest)
        for path, digest in listed_indexes(content).items()
        if path.endswith("Packages")
    )
    return tuple(path for path, digest in indexes if path.is_file() and sha256_file(path) == digest)


def signed_packages(root: Path) -> set[tuple[str, str, str]]:
    lists, tool = under(root, LISTS_DIR), _verifier()
    found: set[tuple[str, str, str]] = set()
    if tool is None:
        print(
            f"lim: neither {' nor '.join(VERIFIERS)} is installed, so lim cannot check the signed "
            "package lists and counts no package as verified. Install one of them; until then a "
            "tamper report may only mean this missing program.",
            file=sys.stderr,
        )
        return found
    with tempfile.TemporaryDirectory() as scratch:
        releases = sorted(lists.glob("*_InRelease"))
        trusted = aptkeys.trusted(root, Path(scratch))
        keys = {release.name: trusted for release in releases} | aptkeys.pinned(root, Path(scratch))
        for release in releases:
            content = _signed_content(tool, release, keys[release.name], Path(scratch))
            for index in () if content is None else _verified_indexes(lists, release, content):
                found |= stanzas(index.read_text(encoding="utf-8"))
    return found
