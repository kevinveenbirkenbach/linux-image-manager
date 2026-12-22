import base64
import binascii
import hashlib
import re
import sys
from pathlib import Path

from lim.core.errors import LimError
from lim.image.security.tamper.settings import under

TRUSTED_FILE = Path("/etc/apt/trusted.gpg")
TRUSTED_DIR = Path("/etc/apt/trusted.gpg.d")
SOURCES_FILE = Path("/etc/apt/sources.list")
SOURCES_DIR = Path("/etc/apt/sources.list.d")
ARMOR_BEGIN = "-----BEGIN PGP"
QUOTED = '\\|{}[]<>"^~_=!@#$%&*'
ONE_LINE = re.compile(r"\s*deb(?:-src)?\s+(\[[^\]]*\]\s+|)(\S+)\s+(\S+)")


def _armored_body(lines: list[str]) -> list[str]:
    begins = [index for index, line in enumerate(lines) if line.startswith(ARMOR_BEGIN)]
    if not begins or "" not in lines[begins[0] :]:
        raise LimError("No ASCII-armored OpenPGP block with a header end found.")
    start = lines.index("", begins[0]) + 1
    ends = [index for index in range(start, len(lines)) if lines[index].startswith("-----END PGP")]
    if not ends:
        raise LimError("The ASCII-armored OpenPGP block has no END line.")
    return [line for line in lines[start : ends[0]] if not line.startswith("=")]


def dearmor(text: str) -> bytes:
    body = _armored_body([line.strip() for line in text.splitlines()])
    try:
        return base64.b64decode("".join(body), validate=True)
    except binascii.Error as exc:
        raise LimError(f"The ASCII-armored OpenPGP block is no base64: {exc}") from exc


def _dearmored(text: str, scratch: Path, origin: str) -> Path | None:
    try:
        data = dearmor(text)
    except LimError as exc:
        print(f"lim: skipping the APT keyring {origin}: {exc}", file=sys.stderr)
        return None
    target = scratch / (hashlib.sha256(data).hexdigest() + ".gpg")
    target.write_bytes(data)
    return target


def _keyring_file(path: Path, scratch: Path) -> Path | None:
    if not path.is_file():
        print(f"lim: the APT keyring {path} does not exist.", file=sys.stderr)
        return None
    if path.suffix != ".asc":
        return path
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"lim: skipping the APT keyring {path}: {exc}", file=sys.stderr)
        return None
    return _dearmored(text, scratch, str(path))


def trusted(root: Path, scratch: Path) -> tuple[Path, ...]:
    directory = under(root, TRUSTED_DIR)
    entries = sorted(directory.iterdir()) if directory.is_dir() else []
    candidates = [under(root, TRUSTED_FILE)] if under(root, TRUSTED_FILE).is_file() else []
    candidates += [path for path in entries if path.suffix in (".gpg", ".asc")]
    found = (_keyring_file(path, scratch) for path in candidates)
    return tuple(path for path in found if path is not None)


def release_name(uri: str, suite: str) -> str:
    base = uri.rstrip("/") + "/"
    location = base + suite if suite.endswith("/") else f"{base}dists/{suite}/"
    location = re.sub(r"^[A-Za-z0-9+.-]+://", "", location)
    location = re.sub(r"^[^/@]*@", "", location)
    quoted = "".join(f"%{ord(char):02x}" if char in QUOTED else char for char in location)
    return quoted.replace("/", "_") + "InRelease"


def _one_line(line: str) -> list[tuple[str, tuple[str, ...]]]:
    match = ONE_LINE.match(line.split("#", 1)[0])
    if match is None:
        return []
    words = match[1].strip().strip("[]").split()
    options = dict(option.split("=", 1) for option in words if "=" in option)
    signed_by = tuple(options["signed-by"].split(",")) if "signed-by" in options else ()
    return [(release_name(match[2], match[3]), signed_by)]


def _paragraphs(text: str) -> list[dict[str, str]]:
    paragraphs: list[dict[str, str]] = [{}]
    key = ""
    for line in text.splitlines():
        if not line.strip():
            paragraphs.append({})
        elif line[0] in " \t" and key in paragraphs[-1]:
            paragraphs[-1][key] += "\n" + ("" if line.strip() == "." else line.strip())
        elif not line.startswith("#"):
            key, _, value = line.partition(":")
            key = key.strip().lower()
            paragraphs[-1][key] = value.strip()
    return [paragraph for paragraph in paragraphs if paragraph]


def _signed_by(value: str) -> tuple[str, ...]:
    return (value,) if ARMOR_BEGIN in value else tuple(value.replace(",", " ").split())


def _deb822(text: str) -> list[tuple[str, tuple[str, ...]]]:
    entries = []
    for fields in _paragraphs(text):
        if "enabled" in fields and fields["enabled"].lower() == "no":
            continue
        if "uris" not in fields or "suites" not in fields:
            continue
        signed_by = _signed_by(fields["signed-by"]) if "signed-by" in fields else ()
        entries += [
            (release_name(uri, suite), signed_by)
            for uri in fields["uris"].split()
            for suite in fields["suites"].split()
        ]
    return entries


def _entries(root: Path) -> list[tuple[str, tuple[str, ...]]]:
    directory = under(root, SOURCES_DIR)
    files = [under(root, SOURCES_FILE)] + (
        sorted(directory.iterdir()) if directory.is_dir() else []
    )
    entries = []
    for path in (path for path in files if path.is_file()):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise LimError(f"{path} is no readable APT source list: {exc}") from exc
        if path.suffix == ".sources":
            entries += _deb822(text)
        elif path.suffix == ".list":
            entries += [entry for line in text.splitlines() for entry in _one_line(line)]
    return entries


def _resolved(root: Path, value: str, scratch: Path) -> Path | None:
    if ARMOR_BEGIN in value:
        return _dearmored(value, scratch, "inline Signed-By")
    return _keyring_file(under(root, Path(value)), scratch)


def pinned(root: Path, scratch: Path) -> dict[str, tuple[Path, ...]]:
    pairs = [
        (name, _resolved(root, value, scratch))
        for name, signed_by in _entries(root)
        for value in signed_by
        if value.startswith("/") or ARMOR_BEGIN in value
    ]
    names = {name for name, _ in pairs}
    return {name: tuple(path for key, path in pairs if key == name and path) for name in names}
