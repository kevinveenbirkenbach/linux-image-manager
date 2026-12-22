import ipaddress
from urllib.parse import urlsplit

from lim.core.errors import LimError
from lim.image.security.tang import clevis
from lim.image.security.tang import config as transport_config
from lim.image.security.tang.options import TangOptions

BOOT_UPDATE = "boot-update"
IMAGE = "image"
BINDING_TYPES = (IMAGE, BOOT_UPDATE)
COMPANION_FLAGS = (
    ("--tang-url", "url"),
    ("--tang-transport", "transport"),
    ("--tang-transport-config", "transport_config"),
    ("--tang-adv", "adv"),
    ("--tang-relay-url", "relay_url"),
)
URL_SCHEMES = ("http", "https")
INITRAMFS_READ_KEYS = (
    "Address",
    "AllowedIPs",
    "DNS",
    "MTU",
    "Table",
    "PreUp",
    "PostUp",
    "PreDown",
    "PostDown",
    "SaveConfig",
)


def _check_command(options: TangOptions, command_type: str) -> None:
    if options.binds() and command_type not in BINDING_TYPES:
        raise LimError("--tang-* options need --type image or --type boot-update.")
    if options.remove and command_type != BOOT_UPDATE:
        raise LimError("--remove-tang-unlock needs --type boot-update.")
    if options.remove and options.binds():
        raise LimError("--remove-tang-unlock cannot be combined with the --tang-* binding options.")


def _check_companions(options: TangOptions) -> None:
    for flag, attribute in COMPANION_FLAGS:
        if getattr(options, attribute) is None:
            raise LimError(f"{flag} is required together with the other --tang-* binding options.")


def _check_adv(options: TangOptions) -> None:
    if not options.adv.is_file():
        raise LimError(f"--tang-adv {options.adv} is not a readable file.")
    clevis.read_adv(options.adv)


def _url_host(flag: str, url: str, expectation: str) -> str:
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError as exc:
        raise LimError(f"{flag} {url} is no valid URL; {expectation}.") from exc
    if parts.scheme not in URL_SCHEMES or host is None:
        raise LimError(
            f"{flag} {url} must be an http:// or https:// URL with a host; {expectation}."
        )
    return host


def _peer_values(wg_quick_text: str, wanted: str) -> list[str]:
    values = []
    in_peer = False
    for raw in wg_quick_text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if line.startswith("["):
            in_peer = line.lower() == "[peer]"
            continue
        key, separator, value = line.partition("=")
        if in_peer and separator and key.strip().lower() == wanted:
            values += [item.strip() for item in value.split(",")]
    return values


def _check_key_spelling(wg_quick_text: str) -> None:
    exact = {key.lower(): key for key in INITRAMFS_READ_KEYS}
    for raw in wg_quick_text.splitlines():
        key = raw.split("#", 1)[0].partition("=")[0].strip()
        if key.lower() in exact and key != exact[key.lower()]:
            raise LimError(
                f"WireGuard config key {key} must be spelled {exact[key.lower()]}: the "
                "initramfs reads the interface config by that exact name."
            )


def allowed_networks(wg_quick_text: str) -> list:
    return [
        ipaddress.ip_network(item, strict=False)
        for item in _peer_values(wg_quick_text, "allowedips")
    ]


def _literal_endpoint(endpoint: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    host, _, port = endpoint.rpartition(":")
    bracketed = host.startswith("[") and host.endswith("]")
    try:
        address = ipaddress.ip_address(host[1:-1] if bracketed else host)
        valid = port.isdigit() and bracketed == isinstance(address, ipaddress.IPv6Address)
    except ValueError:
        valid = False
    if not valid:
        raise LimError(
            f"WireGuard Endpoint {endpoint} is not a literal IP address with a port; "
            "give the literal IP address (IPv6 as [address]:port), not a hostname."
        )
    return address


def _endpoint_addresses(wg_quick_text: str) -> list:
    return [_literal_endpoint(item) for item in _peer_values(wg_quick_text, "endpoint")]


def _check_routes_stay_off_the_uplink(networks: list, kept: list) -> None:
    for network in networks:
        covered = [str(address) for address in kept if address in network]
        if network.prefixlen == 0:
            covered = ["default route"]
        if covered:
            raise LimError(
                f"WireGuard AllowedIPs {network} would route the initramfs uplink {covered} "
                "into the tunnel; list only the Tang-side networks."
            )


def _check_wireguard_host(
    url: str, host: str, wg_quick_text: str, relay: ipaddress.IPv4Address | ipaddress.IPv6Address
) -> None:
    _check_key_spelling(wg_quick_text)
    try:
        address = ipaddress.ip_address(host)
        networks = allowed_networks(wg_quick_text)
    except ValueError as exc:
        raise LimError(
            f"--tang-url {url}: host must be a literal IP inside the WireGuard "
            f"[Peer] AllowedIPs ({exc})."
        ) from exc
    if not any(address in network for network in networks):
        raise LimError(
            f"--tang-url {url}: host {host} is outside the WireGuard AllowedIPs "
            f"{[str(network) for network in networks]}."
        )
    _check_routes_stay_off_the_uplink(networks, [*_endpoint_addresses(wg_quick_text), relay])


def _check_direct_url(options: TangOptions, config: transport_config.TransportConfig) -> None:
    host = _url_host("--tang-url", options.url, f"the {config.transport} Tang target is required")
    if config.transport == "wireguard":
        _check_wireguard_host(options.url, host, config.section["config"], config.relay_address)
        return
    onion = config.section["onion"].lower()
    if host.lower() != onion:
        raise LimError(f"--tang-url {options.url}: host {host} must be the onion address {onion}.")


def _check_relay_url(options: TangOptions, config: transport_config.TransportConfig) -> None:
    expected = config.relay_address
    host = _url_host("--tang-relay-url", options.relay_url, f"expected address {expected}")
    try:
        found = ipaddress.ip_address(host)
    except ValueError:
        found = None
    if "@" in urlsplit(options.relay_url).netloc or found != expected:
        raise LimError(
            f"--tang-relay-url {options.relay_url}: host must be the literal IP address "
            f"{expected} without user info."
        )


def _check_retry(config: transport_config.TransportConfig) -> None:
    window = config.window_minutes * 60
    grace = config.grace_minutes * 60
    if config.retry_seconds >= window or config.retry_seconds >= grace:
        raise LimError(
            f"retry_seconds {config.retry_seconds} must be shorter than window_minutes "
            f"{config.window_minutes} ({window} s) and grace_minutes "
            f"{config.grace_minutes} ({grace} s)."
        )


def validate(options: TangOptions, command_type: str) -> None:
    _check_command(options, command_type)
    if not options.binds():
        return
    _check_companions(options)
    transport_config.check_private(options.transport_config)
    config = transport_config.load(options.transport_config)
    if config.transport != options.transport:
        raise LimError(
            f"--tang-transport {options.transport} does not match transport "
            f"{config.transport} in {options.transport_config}."
        )
    _check_adv(options)
    _check_direct_url(options, config)
    _check_relay_url(options, config)
    _check_retry(config)
