import base64
import re

LENGTH_BYTES = 4
ED25519, SECURITY_STICK = (32,), range(1, 256)
FORMS = {
    "ssh-ed25519": ((), (ED25519,)),
    "ssh-rsa": ((), (range(1, 9), range(129, 2050))),
    "ecdsa-sha2-nistp256": ((b"nistp256",), ((65,),)),
    "ecdsa-sha2-nistp384": ((b"nistp384",), ((97,),)),
    "ecdsa-sha2-nistp521": ((b"nistp521",), ((133,),)),
    "sk-ssh-ed25519@openssh.com": ((), (ED25519, SECURITY_STICK)),
    "sk-ecdsa-sha2-nistp256@openssh.com": ((b"nistp256",), ((65,), SECURITY_STICK)),
}
SWITCH = (
    r"(?:no-)?(?:agent-forwarding|port-forwarding|pty|user-rc|x11-forwarding)"
    r"|no-touch-required|restrict|verify-required"
)
SETTING = r"(?:command|from|permitlisten|permitopen)"
OPTION = rf'(?:{SWITCH}|{SETTING}="(?:\\"|\\(?!")|[^"\\])*")'
LINE = re.compile(
    rf"[ \t]*(?:{OPTION}(?:,{OPTION})*[ \t]+)?([a-z]\S+)[ \t]+(\S+)(?:[ \t].*)?\r?",
    re.IGNORECASE,
)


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
    if kind not in FORMS:
        return False
    names, sizes = FORMS[kind]
    parts, fixed = _parts(encoded), [kind.encode(), *names]
    numbers = parts[len(fixed) :]
    return (
        parts[: len(fixed)] == fixed
        and len(numbers) == len(sizes)
        and all(len(number) in allowed for number, allowed in zip(numbers, sizes, strict=True))
    )


def holds_one(text: str) -> bool:
    return any(_is_key(*line.groups()) for line in map(LINE.fullmatch, text.split("\n")) if line)
