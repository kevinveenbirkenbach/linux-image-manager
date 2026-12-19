import argparse
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class BootUpdateOptions:
    check: bool
    add_tor_unlock: bool
    authorized_keys: tuple[Path, ...]
    replace_authorized_keys: bool
    rotate_onion: bool
    rotate_host_keys: bool
    rotate_system_host_keys: bool
    unlock_target: str | None
    accept_boot_files: tuple[Path, ...]


def add_arguments(parser: argparse.ArgumentParser) -> None:
    boot = parser.add_argument_group("boot-update options")
    boot.add_argument(
        "--check", action="store_true", help="List outdated boot files, write nothing."
    )
    boot.add_argument(
        "--add-tor-unlock", action="store_true", help="Install Tor unlock if it is missing."
    )
    boot.add_argument(
        "--authorized-key",
        action="append",
        type=Path,
        metavar="PATH",
        help="Public key dropbear accepts at boot; repeatable.",
    )
    boot.add_argument(
        "--replace-authorized-keys",
        action="store_true",
        help="Keep only the given --authorized-key entries.",
    )
    boot.add_argument("--rotate-onion", action="store_true", help="Generate a new onion address.")
    boot.add_argument(
        "--rotate-host-keys", action="store_true", help="Generate new initramfs SSH host keys."
    )
    boot.add_argument(
        "--rotate-system-host-keys",
        action="store_true",
        help="Let --rotate-host-keys replace the system's OpenSSH host keys where the "
        "initramfs dropbear shares them (mkinitcpio).",
    )
    boot.add_argument(
        "--unlock-target",
        metavar="NAME",
        help="Unlock record to update when boot-update cannot tell which one belongs to the disk.",
    )
    boot.add_argument(
        "--accept-boot-file",
        action="append",
        type=Path,
        metavar="PATH",
        help="Take over the hash of this hand-edited boot file, given by its path on the "
        "server (e.g. /boot/firmware/config.txt); repeatable. Offline boot-update only.",
    )


def from_args(args: argparse.Namespace) -> BootUpdateOptions:
    return BootUpdateOptions(
        check=args.check,
        add_tor_unlock=args.add_tor_unlock,
        authorized_keys=tuple(args.authorized_key or ()),
        replace_authorized_keys=args.replace_authorized_keys,
        rotate_onion=args.rotate_onion,
        rotate_host_keys=args.rotate_host_keys,
        rotate_system_host_keys=args.rotate_system_host_keys,
        unlock_target=args.unlock_target,
        accept_boot_files=tuple(args.accept_boot_file or ()),
    )
