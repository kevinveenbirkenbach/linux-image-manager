import ipaddress
import json
import stat
from dataclasses import dataclass
from pathlib import Path

from lim.core.errors import LimError

SCHEMA_VERSION = 1
COMMON_KEYS = {
    "version",
    "transport",
    "relay_address",
    "window_minutes",
    "grace_minutes",
    "retry_seconds",
}
SECTION_KEYS = {
    "wireguard": {"config"},
    "tor": {"onion", "client_auth_key"},
}
INTEGER_KEYS = ("window_minutes", "grace_minutes", "retry_seconds")


@dataclass(frozen=True)
class TransportConfig:
    transport: str
    section: dict[str, str]
    relay_address: ipaddress.IPv4Address | ipaddress.IPv6Address
    window_minutes: int
    grace_minutes: int
    retry_seconds: int


def check_private(path: Path) -> None:
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError as exc:
        raise LimError(f"--tang-transport-config {path} is unreadable.") from exc
    if mode & 0o077:
        raise LimError(
            f"--tang-transport-config {path} has mode {mode:04o}; group and others "
            "must not read it (use 0600)."
        )


def _unique_keys(pairs: list[tuple[str, object]]) -> dict:
    data = dict(pairs)
    if len(data) < len(pairs):
        raise ValueError("a key is repeated")
    return data


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_keys)
    except OSError as exc:
        raise LimError(f"--tang-transport-config {path} is unreadable.") from exc
    except ValueError as exc:
        raise LimError(
            f"--tang-transport-config {path} must hold valid UTF-8 JSON that names each key once."
        ) from exc
    if not isinstance(data, dict):
        raise LimError(f"--tang-transport-config {path} must hold a JSON object.")
    return data


def _check_keys(path: Path, label: str, found: set[str], allowed: set[str]) -> None:
    unknown = sorted(found - allowed)
    missing = sorted(allowed - found)
    if unknown:
        raise LimError(f"--tang-transport-config {path}: unknown {label} key(s) {unknown}.")
    if missing:
        raise LimError(f"--tang-transport-config {path}: missing {label} key(s) {missing}.")


def _check_integers(path: Path, data: dict) -> None:
    for key in INTEGER_KEYS:
        value = data[key]
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise LimError(f"--tang-transport-config {path}: {key} must be a positive integer.")


def _check_section(path: Path, data: dict) -> dict[str, str]:
    transport = data["transport"]
    if not isinstance(transport, str) or transport not in SECTION_KEYS:
        raise LimError(
            f"--tang-transport-config {path}: transport must be one of {sorted(SECTION_KEYS)}."
        )
    section = data[transport]
    if not isinstance(section, dict):
        raise LimError(f"--tang-transport-config {path}: {transport} must be an object.")
    _check_keys(path, transport, set(section), SECTION_KEYS[transport])
    if not all(isinstance(value, str) and value for value in section.values()):
        raise LimError(
            f"--tang-transport-config {path}: {transport} values must be non-empty strings."
        )
    return section


def _relay_address(path: Path, data: dict) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    try:
        return ipaddress.ip_address(data["relay_address"])
    except ValueError as exc:
        raise LimError(
            f"--tang-transport-config {path}: relay_address must be a literal IP address."
        ) from exc


def load(path: Path) -> TransportConfig:
    data = _read_json(path)
    if data.get("version") != SCHEMA_VERSION or isinstance(data.get("version"), bool):
        raise LimError(
            f"--tang-transport-config {path}: unsupported version {data.get('version')!r}, "
            f"expected {SCHEMA_VERSION}."
        )
    transport = data.get("transport")
    known = isinstance(transport, str) and transport in SECTION_KEYS
    allowed = COMMON_KEYS | {transport} if known else COMMON_KEYS
    _check_keys(path, "top-level", set(data), allowed)
    _check_integers(path, data)
    return TransportConfig(
        transport=transport,
        section=_check_section(path, data),
        relay_address=_relay_address(path, data),
        window_minutes=data["window_minutes"],
        grace_minutes=data["grace_minutes"],
        retry_seconds=data["retry_seconds"],
    )
