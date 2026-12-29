import argparse
from dataclasses import astuple, dataclass, replace
from pathlib import Path

CHECK_OUTDATED = 1
CHECK_FAILED = 2
FORWARDED_FLAGS = (
    ("check", "--check"),
    ("add_tor_unlock", "--add-tor-unlock"),
    ("replace_authorized_keys", "--replace-authorized-keys"),
    ("rotate_onion", "--rotate-onion"),
    ("rotate_host_keys", "--rotate-host-keys"),
    ("rotate_system_host_keys", "--rotate-system-host-keys"),
)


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
    auto_confirm: bool

    def requested(self) -> bool:
        return any(astuple(replace(self, auto_confirm=False)))

    def changes_unlock(self) -> bool:
        return (
            self.add_tor_unlock
            or bool(self.authorized_keys)
            or self.rotate_onion
            or self.rotate_host_keys
        )

    def registers(self) -> bool:
        return (
            self.add_tor_unlock
            or self.rotate_onion
            or self.rotate_host_keys
            or self.replace_authorized_keys
            or bool(self.accept_boot_files)
        )

    def rotates(self) -> bool:
        return self.rotate_onion or self.rotate_host_keys

    def without_rotations(self) -> "BootUpdateOptions":
        return replace(
            self, rotate_onion=False, rotate_host_keys=False, rotate_system_host_keys=False
        )

    def pins_only(self) -> bool:
        return self.unlock_target is not None and not self.registers()


@dataclass(frozen=True)
class BootUpdateMode:
    remote: str | None
    address: str | None
    remote_user: str | None
    running_system: bool

    def remote_requested(self) -> bool:
        return any(value is not None for value in (self.remote, self.address, self.remote_user))


def _record_name(typed: str) -> str:
    if not typed:
        raise argparse.ArgumentTypeError("the name is empty; name a saved unlock record.")
    return typed


def _add_remote_arguments(parser: argparse.ArgumentParser) -> None:
    remote = parser.add_argument_group("remote boot-update options")
    remote.add_argument(
        "--remote",
        type=_record_name,
        metavar="NAME",
        help="Saved unlock record of a running system to update over SSH instead of a disk.",
    )
    remote.add_argument("--address", metavar="HOST", help="Address --remote connects to.")
    remote.add_argument(
        "--remote-user", metavar="USER", help="SSH login of --remote; needs sudo there."
    )
    remote.add_argument("--running-system", action="store_true", help=argparse.SUPPRESS)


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
        help=(
            "Unlock record to update when boot-update cannot tell which one belongs to the disk; "
            "with --add-tor-unlock the image's own hostname also creates a missing one."
        ),
    )
    boot.add_argument(
        "--accept-boot-file",
        action="append",
        type=Path,
        metavar="PATH",
        help="Take over the hash of this hand-edited boot file, given by its path on the "
        "server (e.g. /boot/firmware/config.txt); repeatable. Offline boot-update only.",
    )
    _add_remote_arguments(parser)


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
        auto_confirm=args.auto_confirm,
    )


def forward_flags(options: BootUpdateOptions, directory: str) -> list[str]:
    flags = [flag for field, flag in FORWARDED_FLAGS if getattr(options, field)]
    for index in range(len(options.authorized_keys)):
        flags += ["--authorized-key", f"{directory}/keys/{index}.pub"]
    return flags


def mode_from_args(args: argparse.Namespace) -> BootUpdateMode:
    return BootUpdateMode(
        remote=args.remote,
        address=args.address,
        remote_user=args.remote_user,
        running_system=args.running_system,
    )
