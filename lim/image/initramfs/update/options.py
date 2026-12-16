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
