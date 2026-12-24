import argparse
import sys
from collections.abc import Callable
from dataclasses import astuple, dataclass
from pathlib import Path

from lim import catalog
from lim.core import profiles, system, ui
from lim.core.errors import LimError
from lim.data import crypt, sync
from lim.image import backup, chroot
from lim.image import setup as image_setup
from lim.image import wizard as image_wizard
from lim.image.initramfs.update import entry as boot_update
from lim.image.initramfs.update import options as boot_update_options
from lim.image.security import unlock as image_unlock
from lim.image.security.tang import options as tang_options
from lim.image.security.tang import validate as tang_validate
from lim.image.security.tang.help import TANG_NOTES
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
    "profiles": Command(
        profiles.print_profiles,
        "Hardware Profiles:\n  - Lists the bundled hardware profiles; needs no root.",
        needs_root=False,
    ),
    "remote-unlock": Command(
        image_unlock.remote_unlock,
        "Remote LUKS Boot Unlock:\n"
        "  - Reaches a waiting initramfs over Tor (onion) or plain SSH.\n"
        "  - Runs cryptroot-unlock or presents the passphrase prompt.",
        needs_root=False,
    ),
    "boot-update": Command(
        boot_update.boot_update,
        "Boot Update of an Encrypted Image:\n"
        "  - Opens the LUKS root of a plugged-in lim image and refreshes its initramfs,\n"
        "    or with --remote updates a running system over SSH or Tor.\n"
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
        "Backup Image Setup:\n  - Copies an unmounted memory device with dd to a new image file.",
        needs_root=True,
    ),
    "restore": Command(
        backup.run_restore,
        "Restore Image:\n  - Writes a backup image back to a memory device and overwrites it.",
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

LISTINGS = ("profiles",)


def build_parser() -> argparse.ArgumentParser:
    epilog_lines = ["Available script types:"]
    epilog_lines += [
        f"  {name:<12} - {command.description.splitlines()[0].rstrip(':')}"
        for name, command in COMMANDS.items()
    ]
    parser = argparse.ArgumentParser(
        prog="lim",
        description="Linux Image Manager: manages Linux images and encrypted storage.",
        epilog="\n".join(epilog_lines) + "\n\n" + TANG_NOTES,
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
        "(same schema; may also set arch_download_url and keyserver). "
        "Requires --catalog-sha256.",
    )
    parser.add_argument(
        "--catalog-sha256",
        help="sha256 hex digest the --catalog file must match; lim refuses the file otherwise.",
    )
    profiles.add_arguments(parser)
    boot_update_options.add_arguments(parser)
    tang_options.add_arguments(parser)
    return parser


def _command_arguments(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> tuple[tuple, dict]:
    options = boot_update_options.from_args(args)
    tang = tang_options.from_args(args)
    mode = boot_update_options.mode_from_args(args)
    if args.profile is not None and args.type != "guided":
        parser.error("--profile needs --type guided.")
    if args.type == "boot-update":
        return (options, mode, tang), {}
    if any(astuple(options)) or any(astuple(mode)):
        parser.error("boot-update options need --type boot-update.")
    if args.type == "image":
        return (tang,), {}
    if args.type == "guided":
        return (args.profile,), {"auto_confirm": args.auto_confirm}
    return (), {}


def _use_pinned_catalog(path: Path | None, sha256: str | None) -> None:
    if path is None:
        if sha256 is not None:
            raise LimError("--catalog-sha256 needs --catalog with the catalog file it pins.")
        return
    if sha256 is None:
        raise LimError("--catalog needs --catalog-sha256 with the file's sha256 digest.")
    catalog.use_catalog(path.resolve(), sha256)


def _failure_code(args: argparse.Namespace) -> int:
    checking = args.type == "boot-update" and args.check
    return boot_update_options.CHECK_FAILED if checking else 1


def _announce(name: str, command: Command, *, confirm: bool) -> None:
    ui.header()
    ui.info(f"Selected command: {name}")
    ui.info("Description:")
    print(command.description)
    if confirm:
        input("Press Enter to execute or Ctrl+C to cancel...")


def main(argv: list[str] | None = None) -> None:
    sys.stdout.reconfigure(line_buffering=True, errors="backslashreplace")
    parser = build_parser()
    args = parser.parse_args(argv)
    command = COMMANDS[args.type]
    arguments, keywords = _command_arguments(parser, args)

    if command.needs_root and not boot_update_options.mode_from_args(args).remote_requested():
        system.ensure_root()

    try:
        tang_validate.validate(tang_options.from_args(args), args.type)
        _use_pinned_catalog(args.catalog, args.catalog_sha256)
        if args.type not in LISTINGS:
            _announce(args.type, command, confirm=not args.auto_confirm)
        with system.on_stop(system.interrupt):
            command.func(*arguments, **keywords)
    except LimError as exc:
        ui.error(f"{exc} -> Leaving program.")
        sys.exit(_failure_code(args))
    except KeyboardInterrupt:
        print()
        ui.error("Execution aborted by user.")
        sys.exit(_failure_code(args))
