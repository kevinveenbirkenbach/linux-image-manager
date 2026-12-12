from abc import ABC, abstractmethod
from pathlib import Path

from lim.core import runner, ui
from lim.image.initramfs import keygen
from lim.image.plan import ImagePlan
from lim.image.session import ImageSession


class InitramfsBackend(ABC):
    @abstractmethod
    def luks_package_collection(self) -> str: ...

    @abstractmethod
    def install_authorized_key(self, root: Path, authorized_keys: Path) -> None: ...

    @abstractmethod
    def install_tor_unlock(self, plan: ImagePlan, root: Path) -> str: ...

    @abstractmethod
    def register_encrypted_root(
        self, plan: ImagePlan, session: ImageSession, root: Path
    ) -> None: ...

    @abstractmethod
    def configure_initramfs(self, plan: ImagePlan, root: Path) -> None: ...

    @abstractmethod
    def configures_boot(self, plan: ImagePlan) -> bool: ...

    @abstractmethod
    def configure_bootloader(self, plan: ImagePlan, session: ImageSession, root: Path) -> None: ...

    @abstractmethod
    def host_public_keys(self, root: Path) -> list[str]: ...

    @staticmethod
    def install_tor_files(root: Path, files: tuple[tuple[Path, Path, str], ...]) -> str:
        for source, target, mode in files:
            ui.info(f"Installing {target}...")
            runner.run(["install", "-D", "-m", mode, str(source), str(target)], sudo=True)
        onion_address = keygen.generate_onion_keys(root)
        ui.success(f"Onion unlock address: {onion_address}")
        ui.info(f"Unlock later with: torsocks ssh root@{onion_address}")
        return onion_address
