import re
import tempfile
from abc import ABC, abstractmethod
from pathlib import Path

from lim import packages
from lim.core import fsutil, runner, ui
from lim.image.initramfs import keygen, transport
from lim.image.plan import ImagePlan
from lim.image.security.tang.config import TransportConfig
from lim.image.session import ImageSession
from lim.packages import install_packages, package_installed


class InitramfsBackend(ABC):
    @abstractmethod
    def luks_package_collection(self) -> str: ...

    @abstractmethod
    def install_authorized_key(self, root: Path, authorized_keys: Path) -> None: ...

    @abstractmethod
    def tor_package_collection(self) -> str: ...

    @abstractmethod
    def register_encrypted_root(
        self, plan: ImagePlan, session: ImageSession, root: Path
    ) -> None: ...

    def refuse_finished(self, _root: Path) -> None:
        return None

    @abstractmethod
    def configure_initramfs(self, plan: ImagePlan, root: Path) -> None: ...

    @abstractmethod
    def configures_boot(self, plan: ImagePlan) -> bool: ...

    @abstractmethod
    def configure_bootloader(self, plan: ImagePlan, session: ImageSession, root: Path) -> None: ...

    @abstractmethod
    def host_public_keys(self, root: Path) -> list[str]: ...

    @abstractmethod
    def tor_files(self, root: Path) -> tuple[tuple[Path, Path, str], ...]: ...

    @abstractmethod
    def authorized_keys_path(self, root: Path) -> Path: ...

    @abstractmethod
    def enable_tor_boot(self, root: Path, boot: Path) -> None: ...

    @abstractmethod
    def create_initramfs(self, root: Path) -> None: ...

    @abstractmethod
    def rebuild_initramfs(self, root: Path) -> None: ...

    @abstractmethod
    def rotate_host_keys(self, root: Path) -> None: ...

    @abstractmethod
    def package_family(self) -> str: ...

    @abstractmethod
    def unlock_command(self) -> str: ...

    @abstractmethod
    def tang_hook_files(self, root: Path) -> tuple[transport.Placement, ...]: ...

    @abstractmethod
    def tang_package_collection(self) -> str: ...

    def enable_tang_transport(self, _root: Path) -> None:
        return None

    def disable_tang_transport(self, _root: Path) -> None:
        return None

    def install_tang_transport(
        self, root: Path, transport_config: TransportConfig, config_path: Path
    ) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            data = transport.data_placements(root, transport_config, config_path, Path(scratch))
            transport.clear(root)
            self.install_files(root, (*self.tang_hook_files(root), *data))
        self.enable_tang_transport(root)

    def remove_tang_transport(self, root: Path) -> None:
        self.disable_tang_transport(root)
        for _, target, _ in self.tang_hook_files(root):
            fsutil.refuse_symlinks(root, target)
            target.unlink(missing_ok=True)
        transport.clear(root)

    @abstractmethod
    def initramfs_lister(self) -> list[str]: ...

    def root_entries(self) -> dict[str, re.Pattern[str]]:
        return {}

    def passphrase_entries(self) -> dict[str, re.Pattern[str]]:
        return self.root_entries()

    @abstractmethod
    def initramfs_images(self, root: Path, boot: Path) -> list[Path]: ...

    @abstractmethod
    def host_key_paths(self) -> tuple[str, ...]: ...

    def shared_host_key_paths(self) -> tuple[str, ...]:
        return ()

    def boot_config_paths(self, _root: Path) -> tuple[str, ...]:
        return ()

    def private_image_config(self, _root: Path) -> dict[Path, str]:
        return {}

    def tor_files_installed(self, root: Path) -> bool:
        return any(target.exists() for _, target, _ in self.tor_files(root))

    def tor_boot_enabled(self, root: Path) -> bool:
        return self.tor_files_installed(root)

    def missing_tor_packages(self, distribution: str, root: Path) -> list[str]:
        return [
            name
            for name in packages.get_packages(self.tor_package_collection())
            if not package_installed(distribution, root, name)
        ]

    @staticmethod
    def install_tor_packages(distribution: str, root: Path, names: list[str]) -> None:
        if names:
            install_packages(distribution, root, " ".join(names))

    def install_tor_unlock(self, distribution: str, root: Path) -> str:
        ui.info("Setting up remote unlock via Tor onion service...")
        self.install_tor_packages(distribution, root, self.missing_tor_packages(distribution, root))
        return self.install_tor_files(root, self.tor_files(root))

    @staticmethod
    def install_files(root: Path, files: tuple[tuple[Path, Path, str], ...]) -> None:
        for _, target, _ in files:
            fsutil.refuse_symlinks(root, target)
        for source, target, mode in files:
            ui.info(f"Installing {target}...")
            runner.run(["install", "-D", "-m", mode, str(source), str(target)], sudo=True)

    def install_tor_files(self, root: Path, files: tuple[tuple[Path, Path, str], ...]) -> str:
        InitramfsBackend.install_files(root, files)
        onion_address = keygen.generate_onion_keys(root)
        ui.success(f"Onion unlock address: {onion_address}")
        command = self.unlock_command()
        login = f"-t root@{onion_address} {command}" if command else f"root@{onion_address}"
        ui.info(f"Unlock later with: torsocks ssh {login}")
        return onion_address
