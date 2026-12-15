import argparse
import sys
from collections.abc import Callable
from dataclasses import astuple, dataclass
from pathlib import Path

from lim import catalog
from lim.core import system, ui
from lim.core.errors import LimError
from lim.data import crypt, sync
from lim.image import backup, chroot
from lim.image import setup as image_setup
from lim.image import wizard as image_wizard
from lim.image.initramfs.update import run as boot_update
from lim.image.initramfs.update.options import BootUpdateOptions
from lim.image.security import unlock as image_unlock
from lim.storage import raid1, single_drive


@dataclass(frozen=True)
class Command:
    func: Callable[..., None]
    description: str
    needs_root: bool


COMMANDS: dict[str, Command] = {
    "image": Command(
        image_setup.run_setup,
        "Linux Image Setup:\n"
        "  - Creates partitions and formats them.\n"
        "  - Transfers the Linux image file to the device.\n"
        "  - Configures boot and root partitions.",
        needs_root=True,
    ),
    "guided": Command(
        image_wizard.run_guided,
        "Guided Encrypted Linux Image Setup (default command):\n"
        "  - Walks through flashing a Linux image (Arch, Raspberry Pi OS, ...) onto a device.\n"
        "  - Encrypts the root with LUKS and enables remote unlock over Tor.",
        needs_root=True,
    ),
    "remote-unlock": Command(
        image_unlock.remote_unlock,
        "Remote LUKS Boot Unlock:\n"
        "  - Reaches a waiting initramfs over Tor (onion) or plain SSH.\n"
        "  - Runs cryptroot-unlock or presents the passphrase prompt.",
        needs_root=False,
    ),
    "boot-update": Command(
        boot_update.run_boot_update,
        "Offline Boot Update of an Encrypted Image:\n"
        "  - Opens the LUKS root of a plugged-in lim image and refreshes its initramfs.\n"
        "  - Adds or refreshes Tor unlock, unlock keys; rotates onion or host keys on request.",
        needs_root=True,
    ),
    "single": Command(
        single_drive.setup,
        "Single Drive Encryption Setup:\n"
        "  - Sets up disk encryption using LUKS on one drive.\n"
        "  - Configures a Btrfs file system for secure storage.",
        needs_root=True,
    ),
    "raid1": Command(
        raid1.setup,
        "RAID1 Encryption Setup:\n"
        "  - Configures a virtual RAID1 with two drives.\n"
        "  - Uses LUKS encryption and a Btrfs RAID1 file system for redundancy.",
        needs_root=True,
    ),
    "backup": Command(
        backup.run_backup,
        "Backup Image Setup:\n"
        "  - Creates an image backup from a memory device to a file.\n"
        "  - Uses dd to transfer the image from the specified device to an image file.",
        needs_root=True,
    ),
    "chroot": Command(
        chroot.run_chroot,
        "Chroot Environment Setup:\n"
        "  - Mounts partitions and configures the chroot environment for a Linux image.\n"
        "  - Provides a shell within the Linux image for system maintenance.",
        needs_root=True,
    ),
    "mount": Command(
        single_drive.mount,
        "Mount Encrypted Storage:\n  - Unlocks a LUKS partition and mounts it.",
        needs_root=True,
    ),
    "umount": Command(
        single_drive.umount,
        "Unmount Encrypted Storage:\n  - Unmounts a LUKS partition and closes the mapper.",
        needs_root=True,
    ),
    "single-boot": Command(
        single_drive.mount_on_boot,
        "Single Drive Automount Setup:\n"
        "  - Creates a LUKS keyfile and registers it in crypttab and fstab.",
        needs_root=True,
    ),
    "raid1-boot": Command(
        raid1.mount_on_boot,
        "RAID1 Automount Setup:\n"
        "  - Creates LUKS keyfiles for both drives and registers them in crypttab/fstab.",
        needs_root=True,
    ),
    "unlock": Command(
        crypt.unlock,
        "Unlock Data:\n  - Decrypts the encfs data store into the decrypted folder.",
        needs_root=False,
    ),
    "lock": Command(
        crypt.lock,
        "Lock Data:\n  - Unmounts the decrypted encfs folder.",
        needs_root=False,
    ),
    "import": Command(
        sync.import_from_system,
        "Import Data:\n  - Copies personal data from the system into the encrypted store.",
        needs_root=False,
    ),
    "export": Command(
        sync.export_to_system,
        "Export Data:\n  - Copies personal data from the encrypted store back to the system.",
        needs_root=False,
    ),
}


def build_parser() -> argparse.ArgumentParser:
    epilog_lines = ["Available script types:"]
    epilog_lines += [
        f"  {name:<12} - {command.description.splitlines()[0].rstrip(':')}"
        for name, command in COMMANDS.items()
    ]
    parser = argparse.ArgumentParser(
        prog="lim",
        description="Linux Image Manager: manages Linux images and encrypted storage.",
        epilog="\n".join(epilog_lines),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--type",
        default="guided",  # nocheck: clean.default-value -- optional CLI flag, documented default
        choices=list(COMMANDS.keys()),
        help="Command to execute (default: guided).",
    )
    parser.add_argument(
        "--auto-confirm",
        action="store_true",
        help="Automatically confirm execution without prompting the user.",
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        help="Image catalog to use instead of the bundled lim/distributions.yml "
        "(same schema; may also set arch_download_url and keyserver).",
    )
    _add_boot_update_options(parser)
    return parser


def _add_boot_update_options(parser: argparse.ArgumentParser) -> None:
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


def boot_update_options(args: argparse.Namespace) -> BootUpdateOptions:
    return BootUpdateOptions(
        check=args.check,
        add_tor_unlock=args.add_tor_unlock,
        authorized_keys=tuple(args.authorized_key or ()),
        replace_authorized_keys=args.replace_authorized_keys,
        rotate_onion=args.rotate_onion,
        rotate_host_keys=args.rotate_host_keys,
        rotate_system_host_keys=args.rotate_system_host_keys,
        unlock_target=args.unlock_target,
    )


def _command_arguments(parser: argparse.ArgumentParser, args: argparse.Namespace) -> tuple:
    options = boot_update_options(args)
    if args.type == "boot-update":
        return (options,)
    if any(astuple(options)):
        parser.error("boot-update options need --type boot-update.")
    return ()


def main(argv: list[str] | None = None) -> None:
    sys.stdout.reconfigure(line_buffering=True)
    parser = build_parser()
    args = parser.parse_args(argv)
    command = COMMANDS[args.type]
    arguments = _command_arguments(parser, args)

    if command.needs_root:
        system.ensure_root()

    ui.header()
    ui.info(f"Selected command: {args.type}")
    ui.info("Description:")
    print(command.description)

    try:
        if args.catalog is not None:
            catalog.use_catalog(args.catalog.resolve())
        if not args.auto_confirm:
            input("Press Enter to execute or Ctrl+C to cancel...")
        command.func(*arguments)
    except LimError as exc:
        ui.error(f"{exc} -> Leaving program.")
        sys.exit(1)
    except KeyboardInterrupt:
        print()
        ui.error("Execution aborted by user.")
        sys.exit(1)
