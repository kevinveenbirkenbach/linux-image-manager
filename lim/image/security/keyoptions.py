import ipaddress
import re

SWITCH = (
    r"(?:no-)?(?:agent-forwarding|port-forwarding|pty|user-rc|x11-forwarding)"
    r"|no-touch-required|restrict|verify-required"
)
VALUE = r'"(?:\\"|\\(?!")|[^"\\])*"'
OPTION = rf"(?:{SWITCH}|(?:command|from|permitlisten|permitopen)={VALUE})"
OPTION_FOR_DROPBEAR = (
    r"(?:no-(?:agent-forwarding|port-forwarding|pty|x11-forwarding)"
    r"|no-touch-required|restrict|verify-required"
    r'|permitopen="[^\s"/\\]+:(?:\*|[0-9]{1,5})")'
)
SETTING = re.compile(
    rf"(command|from|permitlisten|permitopen)=({VALUE})",
    re.IGNORECASE | re.ASCII,
)
ONLY_ONCE = ("command", "from")
PLACE = re.compile(r"(?:\[[^\s\[\]]+\]|[^\s:/\[\]]{0,1024})[:/](?:\*|0*([0-9]{1,5}))")
HIGHEST_PORT = 65535
WILDCARD = re.compile(
    r"[0-9.?]*\*[0-9.*?]*|(?=.*\?)[0-9?]+(?:\.[0-9?]+){3}|(?=.*[*?])[0-9a-f.*?]*:[0-9a-f:.*?]*",
    re.IGNORECASE,
)
NAME = re.compile(r"[^\s/]+")
OPTIONS = re.compile(OPTION, re.IGNORECASE | re.ASCII)
FROM = re.compile(rf"\bfrom={VALUE}", re.IGNORECASE)


def _is_network(entry: str) -> bool:
    try:
        ipaddress.ip_network(entry)
    except ValueError:
        return False
    return entry.rpartition("/")[2].isdecimal()


def _is_address(entry: str) -> bool:
    try:
        ipaddress.ip_address(entry)
    except ValueError:
        return WILDCARD.fullmatch(entry) is not None
    return True


def _lets_an_address_in(value: str) -> bool:
    entries = value.split(",")
    plain = [entry.removeprefix("!") for entry in entries]
    readable = all(_is_network(one) if "/" in one else NAME.fullmatch(one) for one in plain)
    wanted = [entry for entry in entries if not entry.startswith("!")]
    return readable and any("/" in entry or _is_address(entry) for entry in wanted)


def _opens_a_place(value: str) -> bool:
    place = PLACE.fullmatch(value)
    return place is not None and (place[1] is None or 0 < int(place[1]) <= HIGHEST_PORT)


def _listens_somewhere(value: str) -> bool:
    return _opens_a_place(value if ":" in value else f"*:{value}")


CHECKS = {
    "from": _lets_an_address_in,
    "permitlisten": _listens_somewhere,
    "permitopen": _opens_a_place,
}


def names(options: str) -> set[str]:
    return {option.partition("=")[0].lower() for option in OPTIONS.findall(options)}


def without_spaces_in_from(text: str) -> str:
    return FROM.sub(lambda found: re.sub(r"[ \t]+", "", found[0]), text)


def are_taken(options: str) -> bool:
    settings = [(name.lower(), value[1:-1]) for name, value in SETTING.findall(options)]
    names = [name for name, _ in settings]
    return all(names.count(name) <= 1 for name in ONLY_ONCE) and all(
        CHECKS[name](value) for name, value in settings if name in CHECKS
    )
