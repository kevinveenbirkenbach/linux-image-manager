import base64
import itertools
import re

KIND = re.compile(r"ssh-(ed25519|rsa)|ecdsa-\S+|sk-\S+")
LENGTH_BYTES = 4


def _parts(encoded: str) -> list[bytes]:
    try:
        rest = base64.b64decode(encoded, validate=True)
    except ValueError:
        return []
    parts = []
    while rest:
        end = LENGTH_BYTES + int.from_bytes(rest[:LENGTH_BYTES], "big")
        if end > len(rest):
            return []
        parts.append(rest[LENGTH_BYTES:end])
        rest = rest[end:]
    return parts


def _is_key(kind: str, encoded: str) -> bool:
    if not KIND.fullmatch(kind):
        return False
    parts = _parts(encoded)
    return parts[:1] == [kind.encode()] and any(parts[1:])


def holds_one(text: str) -> bool:
    entries = [line.split() for line in text.splitlines() if not line.lstrip().startswith("#")]
    return any(_is_key(*pair) for words in entries for pair in itertools.pairwise(words))
