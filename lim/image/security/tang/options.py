import argparse
from dataclasses import dataclass
from pathlib import Path

TRANSPORTS = ("wireguard", "tor")


@dataclass(frozen=True)
class TangOptions:
    url: str | None
    transport: str | None
    transport_config: Path | None
    adv: Path | None
    relay_url: str | None
    remove: bool

    def binds(self) -> bool:
        return any(
            value is not None
            for value in (self.url, self.transport, self.transport_config, self.adv, self.relay_url)
        )


NO_TANG = TangOptions(
    url=None, transport=None, transport_config=None, adv=None, relay_url=None, remove=False
)


def add_arguments(parser: argparse.ArgumentParser) -> None:
    tang = parser.add_argument_group("tang unlock options (--type image, boot-update)")
    tang.add_argument(
        "--tang-url", metavar="URL", help="Direct Tang URL the initramfs fetches from."
    )
    tang.add_argument(
        "--tang-transport",
        choices=TRANSPORTS,
        help="Transport that reaches --tang-url: wireguard or tor.",
    )
    tang.add_argument(
        "--tang-transport-config",
        type=Path,
        metavar="FILE",
        help="Private (0600) JSON transport config exported for this server.",
    )
    tang.add_argument(
        "--tang-adv",
        type=Path,
        metavar="FILE",
        help="Tang advertisement exported for this server; binding needs no Tang connection.",
    )
    tang.add_argument(
        "--tang-relay-url",
        metavar="URL",
        help="Site probe relay on the site LAN; its host must be the relay IP of the config.",
    )
    tang.add_argument(
        "--remove-tang-unlock",
        action="store_true",
        help="Remove the Clevis binding and every keyslot bound to the Tang server; lim asks first "
        "when that is the last way to unlock the disk from afar (--type boot-update only).",
    )


def from_args(args: argparse.Namespace) -> TangOptions:
    return TangOptions(
        url=args.tang_url,
        transport=args.tang_transport,
        transport_config=args.tang_transport_config,
        adv=args.tang_adv,
        relay_url=args.tang_relay_url,
        remove=args.remove_tang_unlock,
    )
