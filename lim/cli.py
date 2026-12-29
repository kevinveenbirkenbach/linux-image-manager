import argparse
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass

from lim import catalog
from lim.core import device, profiles, system, ui
from lim.core.errors import LimError
from lim.data import crypt, sync
from lim.image import backup, chroot
from lim.image import setup as image_setup
from lim.image import wizard as image_wizard
from lim.image.initramfs.update import entry as boot_update
from lim.image.initramfs.update import options as boot_update_options
from lim.image.security import remote_unlock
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
        "Write an image to a disk and configure it; erases the disk.",
        needs_root=True,
    ),
    "guided": Command(
        image_wizard.run_guided,
        "Set up an encrypted device (the default command); erases its disk.",
        needs_root=True,
    ),
    "profiles": Command(
        profiles.print_profiles,
        "List the prepared hardware profiles for --profile.",
        needs_root=False,
    ),
    "remote-unlock": Command(
        remote_unlock.remote_unlock,
        "Unlock a waiting device from afar, over Tor or SSH.",
        needs_root=False,
    ),
    "boot-update": Command(
        boot_update.boot_update,
        "Update the boot files of an encrypted disk; --remote: over SSH.",
        needs_root=True,
    ),
    "single": Command(
        single_drive.setup,
        "Encrypt one disk with LUKS and Btrfs; erases it.",
        needs_root=True,
    ),
    "raid1": Command(
        raid1.setup,
        "Encrypt two disks as one Btrfs RAID1; erases both.",
        needs_root=True,
    ),
    "backup": Command(
        backup.run_backup,
        "Copy a whole disk to a new image file.",
        needs_root=True,
    ),
    "restore": Command(
        backup.run_restore,
        "Write an image file back to a disk; erases it.",
        needs_root=True,
    ),
    "chroot": Command(
        chroot.run_chroot,
        "Open a shell inside the image on a disk, to repair it.",
        needs_root=True,
    ),
    "mount": Command(
        single_drive.mount,
        "Unlock and mount a disk made with --type single or raid1.",
        needs_root=True,
    ),
    "umount": Command(
        single_drive.umount,
        "Unmount and lock a disk made with --type single or raid1.",
        needs_root=True,
    ),
    "single-boot": Command(
        single_drive.mount_on_boot,
        "Open a --type single disk at every start of this machine.",
        needs_root=True,
    ),
    "raid1-boot": Command(
        raid1.mount_on_boot,
        "Open a --type raid1 pair at every start of this machine.",
        needs_root=True,
    ),
    "unlock": Command(
        crypt.unlock,
        "Open the encrypted data folder (encfs).",
        needs_root=False,
    ),
    "lock": Command(
        crypt.lock,
        "Close the encrypted data folder (encfs).",
        needs_root=False,
    ),
    "import": Command(
        sync.import_from_system,
        "Copy personal data from this machine into the data folder.",
        needs_root=False,
    ),
    "export": Command(
        sync.export_to_system,
        "Copy personal data from the data folder back to this machine.",
        needs_root=False,
    ),
}

LISTINGS = ("profiles",)
ASKS_BEFORE_IT_STARTS = ("guided",)
ERASES_DISKS = ("guided", "image", "single", "raid1", "restore")
HOW_TO_START = """\
Linux Image Manager (lim): writes Linux images to disks and encrypts storage.

Start here:
  lim                   set up an encrypted Raspberry Pi, step by step
  lim --type COMMAND    run one of the commands below
  lim --type profiles   list the devices that --profile knows

Commands:
"""


def build_parser() -> argparse.ArgumentParser:
    table = "\n".join(f"  {name:<14}{command.description}" for name, command in COMMANDS.items())
    parser = argparse.ArgumentParser(
        prog="lim",
        usage="lim [--type COMMAND] [options]",
        description=HOW_TO_START + table,
        epilog=TANG_NOTES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--type",
        default="guided",  # nocheck: clean.default-value -- optional CLI flag, documented default
        choices=list(COMMANDS.keys()),
        metavar="COMMAND",
        help="Command to run, see above (default: guided).",
    )
    parser.add_argument(
        "--auto-confirm",
        action="store_true",
        help="Start without waiting for Enter. Every other question stays, but guided stops when "
        "the hostname has an unlock record already, and boot-update --remove-tang-unlock only "
        "says when it takes the last way to unlock the disk from afar.",
    )
    profiles.add_arguments(parser)
    catalog.add_arguments(parser)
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
    named = options.unlock_target is not None or mode.remote_requested()
    if options.requested() or mode.running_system or named:
        parser.error("boot-update options need --type boot-update.")
    if args.type == "image":
        return (tang,), {}
    if args.type == "guided":
        return (args.profile,), {"auto_confirm": args.auto_confirm}
    return (), {}


def _failure_code(args: argparse.Namespace) -> int:
    checking = args.type == "boot-update" and args.check
    return boot_update_options.CHECK_FAILED if checking else 1


def _announce(name: str, command: Command, *, confirm: bool) -> None:
    ui.header()
    ui.info(f"Selected command: {name}")
    ui.info(command.description)
    if confirm:
        ui.ask("Press Enter to start, or Ctrl+C to stop.")


def _report(problem: BaseException, name: str) -> None:
    if not ui.failure(problem):
        return
    states = device.unfinished()
    for path, state in states.items():
        ui.warning(f"{path} {state}")
    if any(state != backup.RESTORED for state in states.values()):
        ui.info(
            "To finish the disk, start the same command again. If an error stopped lim, solve it "
            "first."
        )
    elif not states and name in ERASES_DISKS:
        ui.info("No disk was changed.")


def _run(args: argparse.Namespace, arguments: tuple, keywords: dict) -> None:
    command = COMMANDS[args.type]
    if command.needs_root and not boot_update_options.mode_from_args(args).remote_requested():
        system.ensure_root()
    tang_validate.validate(tang_options.from_args(args), args.type)
    catalog.use_pinned_catalog(args.catalog, args.catalog_sha256)
    if args.type not in LISTINGS:
        asks_itself = args.type in ASKS_BEFORE_IT_STARTS
        _announce(args.type, command, confirm=not (args.auto_confirm or asks_itself))
    command.func(*arguments, **keywords)


def _run_and_report(args: argparse.Namespace, arguments: tuple, keywords: dict) -> None:
    try:
        _run(args, arguments, keywords)
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        sys.exit(_failure_code(args))
    except (LimError, KeyboardInterrupt, EOFError, OSError, ValueError) as problem:
        _report(problem, args.type)
        sys.exit(_failure_code(args))


def main(argv: list[str] | None = None) -> None:
    ui.share_the_streams()
    sys.stdout.reconfigure(line_buffering=True, errors="backslashreplace")
    parser = build_parser()
    args = parser.parse_args(argv)
    arguments, keywords = _command_arguments(parser, args)
    with system.on_stop(system.interrupt):
        _run_and_report(args, arguments, keywords)
