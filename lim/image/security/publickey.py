import base64
import re
from itertools import chain
from pathlib import Path

from lim.image.security import keyoptions

LENGTH_BYTES = 4
ED25519, SECURITY_STICK = (32,), range(1, 256)
STICK_PREFIX = "sk-"
SERVERS_BEFORE_OPENSSH_8_2 = ("retropie",)
OPTIONS_THEY_DO_NOT_KNOW = ("no-touch-required", "verify-required")
FORMS = {
    "ssh-ed25519": ((), (ED25519,)),
    "ssh-rsa": ((), (range(1, 9), range(129, 2050))),
    "ecdsa-sha2-nistp256": ((b"nistp256",), ((65,),)),
    "ecdsa-sha2-nistp384": ((b"nistp384",), ((97,),)),
    "ecdsa-sha2-nistp521": ((b"nistp521",), ((133,),)),
    "sk-ssh-ed25519@openssh.com": ((), (ED25519, SECURITY_STICK)),
    "sk-ecdsa-sha2-nistp256@openssh.com": ((b"nistp256",), ((65,), SECURITY_STICK)),
}
PRIMES_AND_CONSTANTS = {
    b"nistp256": (
        2**256 - 2**224 + 2**192 + 2**96 - 1,
        0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B,
    ),
    b"nistp384": (
        2**384 - 2**128 - 2**96 + 2**32 - 1,
        0xB3312FA7E23EE7E4988E056BE3F82D19181D9C6EFE8141120314088F5013875AC656398D8A2ED19D2A85C8EDD3EC2AEF,
    ),
    b"nistp521": (
        2**521 - 1,
        0x51953EB9618E1C9A1F929A21A0B68540EEA2DA725B99B315F3B8B489918EF109E156193951EC7E937B1652C0BD3BB1BF073573DF883D2C34F1EF451FD46B503F00,
    ),
}
UNCOMPRESSED = 4
LINE = re.compile(
    rf"[ \t]*(?:({keyoptions.OPTION}(?:,{keyoptions.OPTION})*)[ \t]+)?"
    r"([a-z]\S+)[ \t]+(\S+)(?:[ \t].*)?\r?",
    re.IGNORECASE | re.ASCII,
)
LINE_FOR_DROPBEAR = re.compile(
    rf"(?:({keyoptions.OPTION_FOR_DROPBEAR}(?:,{keyoptions.OPTION_FOR_DROPBEAR})*) )?"
    r"([a-z]\S+) (\S+)(?: [^\x00-\x1f\x7f]*)?\r?",
    re.IGNORECASE | re.ASCII,
)
LONGEST_FOR_DROPBEAR = 4000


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


def _lies_on(curve: bytes, point: bytes) -> bool:
    prime, constant = PRIMES_AND_CONSTANTS[curve]
    middle = (len(point) + 1) // 2
    x, y = (int.from_bytes(part, "big") for part in (point[1:middle], point[middle:]))
    return (
        point[0] == UNCOMPRESSED
        and max(x, y) < prime
        and (y * y - x * x * x + 3 * x - constant) % prime == 0
    )


def _is_key(kind: str, encoded: str) -> bool:
    if kind not in FORMS:
        return False
    names, sizes = FORMS[kind]
    parts, fixed = _parts(encoded), [kind.encode(), *names]
    numbers = parts[len(fixed) :]
    return (
        parts[: len(fixed)] == fixed
        and len(numbers) == len(sizes)
        and all(len(number) in allowed for number, allowed in zip(numbers, sizes, strict=True))
        and all(_lies_on(curve, numbers[0]) for curve in names)
    )


def _usable(rows: list[str], form: re.Pattern[str]) -> list[tuple[str, str]]:
    lines = filter(None, map(form.fullmatch, rows))
    return [
        (options, kind)
        for options, kind, encoded in (line.groups(default="") for line in lines)
        if keyoptions.are_taken(options) and _is_key(kind, encoded)
    ]


def holds_one(text: str) -> bool:
    return bool(_usable(text.split("\n"), LINE))


def holds_one_without_the_spaces_in_from(text: str) -> bool:
    return holds_one(keyoptions.without_spaces_in_from(text))


def unlocks_a_disk(text: str) -> bool:
    rows = [row for row in text.split("\n") if len(row.encode()) <= LONGEST_FOR_DROPBEAR]
    return bool(_usable(rows, LINE_FOR_DROPBEAR))


def why_no_unlock(path: Path) -> str:
    return (
        f"{path} holds no key that lim takes for the unlock over SSH: dropbear, the small SSH "
        "server at the start, refuses options such as from or pty, tabs and a second space, and "
        "a command in the line runs instead of the one lim sends. Take the line as ssh-keygen "
        "wrote it, and set the options on the finished system."
    )


def _newer_parts(options: str, kind: str) -> list[str]:
    stick = ["the key of a security stick"] if kind.startswith(STICK_PREFIX) else []
    newer = [name for name in OPTIONS_THEY_DO_NOT_KNOW if name in keyoptions.names(options)]
    return [*stick, *(f"the option {name}" for name in newer)]


def too_new_for(distribution: str | None, text: str) -> str:
    if distribution not in SERVERS_BEFORE_OPENSSH_8_2:
        return ""
    parts = [_newer_parts(*line) for line in _usable(text.split("\n"), LINE)]
    return " and ".join(dict.fromkeys(chain(*parts))) if all(parts) else ""
