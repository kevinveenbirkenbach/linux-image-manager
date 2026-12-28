import base64
import itertools

LENGTH_BYTES = 4
ED25519, CURVE, SECURITY_STICK = (32,), (8,), range(1, 256)
SIZES = {
    "ssh-ed25519": (ED25519,),
    "ssh-rsa": (range(1, 9), range(129, 2050)),
    "ecdsa-sha2-nistp256": (CURVE, (65,)),
    "ecdsa-sha2-nistp384": (CURVE, (97,)),
    "ecdsa-sha2-nistp521": (CURVE, (133,)),
    "sk-ssh-ed25519@openssh.com": (ED25519, SECURITY_STICK),
    "sk-ecdsa-sha2-nistp256@openssh.com": (CURVE, (65,), SECURITY_STICK),
}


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
    if kind not in SIZES:
        return False
    parts, sizes = _parts(encoded), ((len(kind),), *SIZES[kind])
    return (
        parts[:1] == [kind.encode()]
        and len(parts) == len(sizes)
        and all(len(part) in allowed for part, allowed in zip(parts, sizes, strict=True))
    )


def holds_one(text: str) -> bool:
    entries = [line.split() for line in text.splitlines() if not line.lstrip().startswith("#")]
    return any(_is_key(*pair) for words in entries for pair in itertools.pairwise(words))
