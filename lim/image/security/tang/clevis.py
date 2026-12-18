import base64
import binascii
import json
import re
from dataclasses import dataclass
from pathlib import Path

from lim.core.errors import LimError

LIST_LINE = re.compile(r"^(\d+): (\w+) '(.*)'$")
SSS_THRESHOLD = 1


@dataclass(frozen=True)
class Binding:
    slot: int
    urls: frozenset[str]
    advs: frozenset[str]


@dataclass(frozen=True)
class ListedPin:
    pin: str
    threshold: int | None
    urls: frozenset[str]


def _b64decode(segment: str) -> bytes:
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def canonical_keys(adv: dict) -> str:
    try:
        keys = json.loads(_b64decode(adv["payload"])) if "payload" in adv else adv
        members = keys["keys"]
        return json.dumps(sorted(json.dumps(key, sort_keys=True) for key in members))
    except (KeyError, TypeError, ValueError, binascii.Error) as exc:
        raise LimError("The Tang advertisement holds no key set (keys or a JWS payload).") from exc


def read_adv(path: Path) -> dict:
    try:
        adv = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise LimError(f"--tang-adv {path} holds no readable JSON advertisement.") from exc
    if not isinstance(adv, dict):
        raise LimError(f"--tang-adv {path} must hold a JSON object.")
    canonical_keys(adv)
    return adv


def pin_config(adv: dict, relay_url: str, direct_url: str) -> str:
    tang = [{"url": url, "adv": adv} for url in (relay_url, direct_url)]
    return json.dumps({"t": SSS_THRESHOLD, "pins": {"tang": tang}}, separators=(",", ":"))


def bind_argv(device: str, config: str) -> list[str]:
    return ["clevis", "luks", "bind", "-d", device, "-y", "sss", config]


def unbind_argv(device: str, slot: int) -> list[str]:
    return ["clevis", "luks", "unbind", "-d", device, "-s", str(slot), "-f"]


def list_argv(device: str) -> list[str]:
    return ["clevis", "luks", "list", "-d", device]


def metadata_argv(device: str) -> list[str]:
    return ["cryptsetup", "luksDump", "--dump-json-metadata", device]


def _listed_urls(pin: str, config: dict) -> list[str]:
    if pin == "tang":
        return [config["url"]]
    if pin != "sss":
        return []
    return [
        url
        for name, items in config["pins"].items()
        for item in items
        for url in _listed_urls(name, item)
    ]


def _listed_pin(pin: str, raw: str) -> ListedPin:
    try:
        config = json.loads(raw)
        threshold = config["t"] if pin == "sss" else None
        return ListedPin(pin, threshold, frozenset(_listed_urls(pin, config)))
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise LimError(f"clevis luks list printed an unreadable {pin} pin config.") from exc


def parse_list(text: str) -> dict[int, ListedPin]:
    listed = {}
    for line in text.splitlines():
        match = LIST_LINE.match(line.strip())
        if match is not None:
            listed[int(match.group(1))] = _listed_pin(match.group(2), match.group(3))
    return listed


def _header(segment: str) -> dict:
    return json.loads(_b64decode(segment))


def _header_pins(header: dict) -> list[tuple[str, str]]:
    clevis = header["clevis"]
    if clevis["pin"] == "tang":
        return [(clevis["tang"]["url"], canonical_keys(clevis["tang"]["adv"]))]
    if clevis["pin"] != "sss":
        return []
    return [pin for jwe in clevis["sss"]["jwe"] for pin in _header_pins(_header(jwe.split(".")[0]))]


def _token_binding(slot: str, token: dict) -> Binding:
    pins = _header_pins(_header(token["jwe"]["protected"]))
    return Binding(int(slot), frozenset(url for url, _ in pins), frozenset(adv for _, adv in pins))


def bindings(metadata: str) -> list[Binding]:
    if not metadata.strip():
        return []
    try:
        tokens = json.loads(metadata)["tokens"].values()
        found = [
            _token_binding(slot, token)
            for token in tokens
            if token["type"] == "clevis"
            for slot in token["keyslots"]
        ]
    except (KeyError, TypeError, ValueError, binascii.Error) as exc:
        raise LimError("The LUKS2 metadata holds a Clevis token lim cannot read.") from exc
    return sorted(found, key=lambda binding: binding.slot)


def carries(binding: Binding, adv_keys: str, urls: frozenset[str]) -> bool:
    return binding.urls == urls and binding.advs == frozenset({adv_keys})


def server_bindings(found: list[Binding], urls: frozenset[str]) -> list[Binding]:
    return [binding for binding in found if binding.urls & urls]


def listed_matches(listed: dict[int, ListedPin], slot: int, urls: frozenset[str]) -> bool:
    return slot in listed and listed[slot] == ListedPin("sss", SSS_THRESHOLD, urls)


def slot_names(found: list[Binding]) -> str:
    return ", ".join(str(binding.slot) for binding in found)


def resolve_duplicates(
    found: list[Binding], adv_keys: str, urls: frozenset[str]
) -> tuple[Binding, list[Binding]]:
    carriers = [binding for binding in found if carries(binding, adv_keys, urls)]
    if not carriers:
        raise LimError(
            f"Clevis keyslots {slot_names(found)} are bound to this Tang server, but none "
            "carries the given --tang-adv with the relay and direct URL; lim changes none of them."
        )
    keep = min(carriers, key=lambda binding: binding.slot)
    return keep, [binding for binding in found if binding is not keep]


def duplicate_groups(found: list[Binding]) -> list[list[Binding]]:
    groups: list[list[Binding]] = []
    for binding in (binding for binding in found if binding.urls):
        matches = [group for group in groups if any(binding.urls & o.urls for o in group)]
        if matches:
            matches[0].append(binding)
        else:
            groups.append([binding])
    return [group for group in groups if len(group) > 1]
