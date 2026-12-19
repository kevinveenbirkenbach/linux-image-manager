import json
from dataclasses import dataclass
from pathlib import Path

from lim.core.errors import LimError

SETTINGS_FILE = Path("/etc/lim/tamper.json")
VERSION = 1
PACKAGE_MANAGERS = ("apt", "pacman")
KEYS = ("version", "boot_dir", "package_manager")


@dataclass(frozen=True)
class Settings:
    boot_dir: Path
    package_manager: str


def under(root: Path, absolute: Path) -> Path:
    return root / absolute.relative_to("/")


def render(settings: Settings) -> str:
    data = {
        "version": VERSION,
        "boot_dir": str(settings.boot_dir),
        "package_manager": settings.package_manager,
    }
    return json.dumps(data, indent=2) + "\n"


def _parse(data: object, path: Path) -> Settings:
    if not isinstance(data, dict):
        raise LimError(f"{path} holds no JSON object.")
    for key in KEYS:
        if key not in data:
            raise LimError(f"{path} misses the key {key!r}.")
    unknown = sorted(set(data) - set(KEYS))
    if unknown:
        raise LimError(f"{path} holds unknown keys: {', '.join(unknown)}.")
    if data["version"] != VERSION:
        raise LimError(f"{path} has version {data['version']!r}; lim reads version {VERSION}.")
    if data["package_manager"] not in PACKAGE_MANAGERS:
        raise LimError(f"{path} names the unknown package manager {data['package_manager']!r}.")
    boot_dir = Path(data["boot_dir"])
    if not boot_dir.is_absolute():
        raise LimError(f"{path} names the boot directory {boot_dir} without an absolute path.")
    return Settings(boot_dir, data["package_manager"])


def load(root: Path) -> Settings:
    path = under(root, SETTINGS_FILE)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise LimError(f"{path} is no readable JSON: {exc}") from exc
    return _parse(data, path)
