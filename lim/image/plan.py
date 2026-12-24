from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_BOOT_SIZE = "+500M"


@dataclass(frozen=True)
class DiskAnswers:
    written: bool
    passphrase: str | None = field(repr=False)
    wipe: bool
    zeros: int


@dataclass(frozen=True)
class SystemAnswers:
    public_key_path: str
    rename_user: bool
    sudo_rights: bool
    password: str = field(repr=False)
    hostname: str
    update: bool
    retroflag: bool


@dataclass
class ImagePlan:
    operation_system: str = "linux"
    distribution: str | None = None
    base_download_url: str | None = None
    image_name: str | None = None
    source_url: str | None = None
    image_checksum: str | None = None
    signing_key_fingerprint: str | None = None
    signature_not_before: int | None = None
    verification_waived: bool = False
    boot_size: str = ""
    luks_memory_cost: str | None = None
    raspberry_pi_version: str | None = None
    architecture: str | None = None
    encrypt_system: bool = False
    tor_unlock: bool = False
    root_filesystem: str = ""
    image_folder: Path = field(default_factory=Path)

    @property
    def formatted_by_lim(self) -> bool:
        return self.distribution == "arch" or self.encrypt_system

    @property
    def download_url(self) -> str | None:
        if self.source_url is not None:
            return self.source_url
        if self.base_download_url is None or self.image_name is None:
            return None
        return f"{self.base_download_url}{self.image_name}"

    @property
    def image_path(self) -> Path:
        return self.image_folder / self.image_name
