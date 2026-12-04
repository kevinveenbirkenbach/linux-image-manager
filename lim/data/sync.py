import re
import time
from dataclasses import dataclass
from pathlib import Path

from lim import config
from lim.core import runner, system, ui
from lim.core.errors import LimError
from lim.data import crypt

MOUNTINFO_PATH = Path("/proc/self/mountinfo")

BACKUP_ITEMS = [
    ".ssh/",
    ".gitconfig",
    ".atom/config.cson",
    ".projectlibre/projectlibre.conf",
    ".local/share/rhythmbox/rhythmdb.xml",
    ".config/keepassxc/keepassxc.ini",
    "Documents/certificates/",
    "Documents/security/",
    "Documents/identity/",
    "Documents/health/",
    "Documents/licenses/",
]


@dataclass(frozen=True)
class SyncOperation:
    source: str
    destination: str
    backup_dir: str
    is_directory: bool


def build_sync_plan(
    mode: str,
    home: Path,
    data_path: Path,
    backup_folder: Path,
) -> list[SyncOperation]:
    operations = []
    for item in BACKUP_ITEMS:
        is_directory = item.endswith("/")
        system_path = home / item
        data_path_item = Path(f"{data_path}{system_path}")
        if mode == "export":
            source, destination = data_path_item, system_path
        elif mode == "import":
            source, destination = system_path, data_path_item
        else:
            raise LimError(f"Unknown sync mode: {mode}")
        ui.info(f"{mode.capitalize()} data from {source} to {destination}...")
        if not (source.is_file() or source.is_dir()):
            ui.warning(f"{source} doesn't exist. Copying data is not possible.")
            continue
        if is_directory:
            backup_dir = Path(f"{backup_folder}{system_path}")
        else:
            backup_dir = Path(f"{backup_folder}{system_path}").parent
        operations.append(
            SyncOperation(
                source=f"{source}/" if is_directory else str(source),
                destination=f"{destination}/" if is_directory else str(destination),
                backup_dir=str(backup_dir),
                is_directory=is_directory,
            )
        )
    return operations


def rsync_command(operation: SyncOperation) -> list[str]:
    command = ["rsync", "-abcEPuvW"]
    if operation.is_directory:
        command.append("--delete")
    command += [f"--backup-dir={operation.backup_dir}", operation.source, operation.destination]
    return command


def execute_sync_plan(operations: list[SyncOperation]) -> None:
    for operation in operations:
        Path(operation.backup_dir).mkdir(parents=True, exist_ok=True)
        destination_dir = (
            Path(operation.destination)
            if operation.is_directory
            else Path(operation.destination).parent
        )
        destination_dir.mkdir(parents=True, exist_ok=True)
        if not operation.is_directory and Path(operation.destination).is_file():
            ui.info("The destination file already exists!")
            ui.info("Difference:")
            runner.run(["diff", operation.destination, operation.source], check=False)
        runner.run(rsync_command(operation))


def _unescape_mount_field(field: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), field)


def is_encfs_mounted(path: Path) -> bool:
    for line in MOUNTINFO_PATH.read_text().splitlines():
        fields, _, filesystem = line.partition(" - ")
        mount_point = fields.split(" ")[4]
        if _unescape_mount_field(mount_point) == str(path) and filesystem.startswith("fuse.encfs "):
            return True
    return False


def ensure_unlocked() -> None:
    if is_encfs_mounted(config.DECRYPTED_PATH):
        return
    ui.info(f"The decrypted folder {config.DECRYPTED_PATH} is locked. You need to unlock it!")
    crypt.unlock()
    if not is_encfs_mounted(config.DECRYPTED_PATH):
        raise LimError(f"{config.DECRYPTED_PATH} is still no encfs mount; nothing was copied.")


def _sync(mode: str) -> None:
    ensure_unlocked()
    backup_folder = config.BACKUP_PATH / mode / time.strftime("%Y%m%d%H%M%S")
    backup_folder.mkdir(parents=True, exist_ok=True)
    operations = build_sync_plan(mode, system.real_home(), config.DATA_PATH, backup_folder)
    execute_sync_plan(operations)


def import_from_system() -> None:
    _sync("import")


def export_to_system() -> None:
    _sync("export")
    user = system.real_user()
    home = system.real_home()
    ui.info("Setting right permissions for imported files...")
    try:
        (home / ".ssh").chmod(0o700)
        for child in (home / ".ssh").rglob("*"):
            child.chmod(0o700 if child.is_dir() else 0o600)
    except OSError as exc:
        raise LimError(f"Failed to set correct ssh permissions: {exc}") from exc
    chowned = runner.run(["chown", "-R", f"{user}:{user}", str(home)], check=False)
    if chowned.returncode != 0:
        ui.warning(f'Not all files could be owned by user "{user}"...')
