import re
import tempfile
from pathlib import Path

from lim import config
from lim.core import device as device_module
from lim.core import fsutil, runner, ui
from lim.core.device import Device
from lim.core.errors import LimError

CHROOT_BINDS = ("dev", "sys", "proc", "dev/pts")
QEMU_TARGET = "usr/bin/qemu-arm-static"
READ_ONLY_MOUNT_OPTIONS = {
    "ext2": "ro",
    "ext3": "ro,noload",
    "ext4": "ro,noload",
    "btrfs": "ro,nologreplay",
}
EXT_JOURNALED = ("ext3", "ext4")
EXT_NEEDS_RECOVERY = re.compile(r"^Filesystem features:.*\bneeds_recovery\b", re.MULTILINE)
BTRFS_PENDING_LOG = re.compile(r"^log_root\s+[1-9]", re.MULTILINE)


class ImageSession:
    def __init__(self, device: Device) -> None:
        self.device = device
        self.working_folder: Path | None = None
        self.boot_mount_path: Path | None = None
        self.root_mount_path: Path | None = None
        self.boot_partition_path = device.partition(1)
        self.root_partition_path = device.partition(2)
        self.root_mapper_path = self.root_partition_path
        self.root_mapper_name: str | None = None
        self.boot_partition_uuid: str | None = None
        self.root_partition_uuid: str | None = None
        self.mounted_binds: list[tuple[str, str]] = []

    def make_working_folder(self) -> None:
        self.working_folder = Path(tempfile.mkdtemp(prefix="linux-image-manager-"))
        ui.info(f"Create temporary working folder in {self.working_folder}")

    def make_mount_folders(self) -> None:
        if self.working_folder is None:
            self.make_working_folder()
        ui.info("Preparing mount paths...")
        self.boot_mount_path = self.working_folder / "boot"
        self.root_mount_path = self.working_folder / "root"
        self.boot_mount_path.mkdir()
        self.root_mount_path.mkdir()

    def root_is_luks(self) -> bool:
        return device_module.blkid_value(self.root_partition_path, "TYPE") == "crypto_LUKS"

    def read_partition_uuids(self) -> None:
        self.root_partition_uuid = device_module.blkid_value(self.root_partition_path, "UUID")
        self.boot_partition_uuid = device_module.blkid_value(self.boot_partition_path, "UUID")
        if self.root_mapper_name is None and self.root_is_luks():
            self.root_mapper_name = f"linux-image-manager-{self.root_partition_uuid}"
            self.root_mapper_path = f"/dev/mapper/{self.root_mapper_name}"

    def _open_root(self, flags: list[str]) -> None:
        if not self.root_is_luks():
            return
        self.root_partition_uuid = device_module.blkid_value(self.root_partition_path, "UUID")
        self.root_mapper_name = f"linux-image-manager-{self.root_partition_uuid}"
        self.root_mapper_path = f"/dev/mapper/{self.root_mapper_name}"
        ui.info(f"Decrypting of {self.root_partition_path} is neccessary...")
        runner.run(
            [
                "cryptsetup",
                "-v",
                *flags,
                "luksOpen",
                self.root_partition_path,
                self.root_mapper_name,
            ],
            sudo=True,
        )

    def decrypt_root(self) -> None:
        self._open_root([])

    def decrypt_root_read_only(self) -> None:
        self._open_root(["--readonly"])

    def _mount(self, boot_options: list[str], root_options: list[str]) -> None:
        if self.boot_mount_path is None:
            raise LimError("Mount folders are not prepared yet.")
        ui.info("Mount boot and root partition...")
        runner.run(
            ["mount", "-v", *boot_options, self.boot_partition_path, str(self.boot_mount_path)],
            sudo=True,
        )
        runner.run(
            ["mount", "-v", *root_options, self.root_mapper_path, str(self.root_mount_path)],
            sudo=True,
        )
        ui.info("Setting uuid variables...")
        self.read_partition_uuids()
        ui.info("The following mounts refering this setup exist:")
        runner.run(["findmnt", "-R", str(self.working_folder)], check=False)

    def mount_partitions(self) -> None:
        self._mount([], [])

    def mount_partitions_read_only(self) -> None:
        root_type = device_module.blkid_value(self.root_mapper_path, "TYPE")
        if root_type not in READ_ONLY_MOUNT_OPTIONS:
            raise LimError(
                f"Cannot mount the root (filesystem type {root_type!r}) read-only without a "
                f"journal replay; supported: {', '.join(READ_ONLY_MOUNT_OPTIONS)}."
            )
        if self._replay_pending(root_type):
            raise LimError(
                f"The {root_type} root was not cleanly unmounted: its journal still waits for a "
                "replay, so a read-only view would show its contents before recovery. Repair "
                "the filesystem (fsck or a normal mount) before checking it."
            )
        self._mount(["-o", "ro"], ["-o", READ_ONLY_MOUNT_OPTIONS[root_type]])

    def _replay_pending(self, root_type: str) -> bool:
        if root_type in EXT_JOURNALED:
            header = runner.output(["dumpe2fs", "-h", self.root_mapper_path], sudo=True)
            return EXT_NEEDS_RECOVERY.search(header) is not None
        if root_type == "btrfs":
            superblock = runner.output(
                ["btrfs", "inspect-internal", "dump-super", self.root_mapper_path], sudo=True
            )
            return BTRFS_PENDING_LOG.search(superblock) is not None
        return False

    def boot_bind_target(self) -> str:
        if (self.root_mount_path / "boot/firmware").is_dir():
            return f"{self.root_mount_path}/boot/firmware"
        return f"{self.root_mount_path}/boot"

    def _bind_targets(self) -> list[tuple[str, str]]:
        root = self.root_mount_path
        return [
            (str(self.boot_mount_path), self.boot_bind_target()),
            *((f"/{name}", f"{root}/{name}") for name in CHROOT_BINDS),
        ]

    def mount_chroot_binds(self) -> None:
        ui.info("Mount chroot environments...")
        binds = self._bind_targets()
        for _, target in binds:
            fsutil.refuse_symlinks(self.root_mount_path, Path(target))
        self.mounted_binds = binds
        for source, target in binds:
            runner.run(["mount", "--bind", source, target], sudo=True)

    def copy_qemu(self) -> None:
        ui.info("Copy qemu binary...")
        fsutil.refuse_symlinks(self.root_mount_path, self.root_mount_path / QEMU_TARGET)
        runner.run(
            ["cp", "-v", f"/{QEMU_TARGET}", str(self.root_mount_path / QEMU_TARGET)],
            sudo=True,
        )

    def copy_resolv_conf(self) -> None:
        ui.info("Copy resolv.conf...")
        fsutil.refuse_symlinks(self.root_mount_path, self.root_mount_path / "etc")
        copied = runner.run(
            [
                "cp",
                "--remove-destination",
                "-v",
                "/etc/resolv.conf",
                f"{self.root_mount_path}/etc/",
            ],
            sudo=True,
            check=False,
        )
        if copied.returncode != 0:
            ui.warning("Failed. Probably there is no internet connection available.")

    def _umount(self, path: str, *, lazy: bool = False) -> None:
        flags = ["-lv"] if lazy else ["-v"]
        result = runner.run(["umount", *flags, path], sudo=True, check=False)
        if result.returncode != 0:
            ui.warning(f"Umounting {path} failed!")

    def _rmdir(self, path: Path | None) -> None:
        if path is None:
            return
        result = runner.run(["rmdir", "-v", str(path)], sudo=True, check=False)
        if result.returncode != 0:
            ui.warning(f"Removing {path} failed!")

    def destructor(self) -> None:
        ui.info("Cleaning up...")
        ui.info("Unmounting everything...")
        root = self.root_mount_path
        if root is not None:
            for _, target in reversed(self.mounted_binds):
                self._umount(target, lazy=target.startswith(f"{root}/dev"))
            self.mounted_binds = []
            self._umount(str(root))
        if self.boot_mount_path is not None:
            self._umount(str(self.boot_mount_path))
        ui.info("Deleting mount folders...")
        self._rmdir(self.root_mount_path)
        self._rmdir(self.boot_mount_path)
        self._rmdir(self.working_folder)
        if self.root_mapper_name and self.root_is_luks():
            ui.info(f"Trying to close decrypted {self.root_mapper_name}...")
            closed = runner.run(
                ["cryptsetup", "-v", "luksClose", self.root_mapper_name],
                sudo=True,
                check=False,
            )
            if closed.returncode != 0:
                ui.warning("Failed.")


_CHROOT_PATH_WITH_SBIN = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


CHROOT_SCRIPTS_PATH = config.CONFIGURATION_PATH / "chroot"


def chroot_run(
    root_mount_path: Path | str,
    argv: list[str],
    *,
    input_text: str | None = None,
    error_msg: str | None = None,
) -> None:
    runner.run(
        ["chroot", str(root_mount_path), "/usr/bin/env", f"PATH={_CHROOT_PATH_WITH_SBIN}", *argv],
        input_text=input_text,
        sudo=True,
        error_msg=error_msg,
    )


def chroot_script(
    root_mount_path: Path | str, name: str, *arguments: str, error_msg: str | None = None
) -> None:
    chroot_run(
        root_mount_path,
        ["/bin/bash", "-s", "--", *arguments],
        input_text=(CHROOT_SCRIPTS_PATH / name).read_text(),
        error_msg=error_msg,
    )


def install_packages(distribution: str, root_mount_path: Path, package_names: str) -> None:
    ui.info(f"Installing {package_names}...")
    names = package_names.split()
    if distribution in ("arch", "manjaro"):
        chroot_run(root_mount_path, ["pacman", "--noconfirm", "-Sy", "--needed", *names])
    elif distribution in ("moode", "retropie", "raspios"):
        chroot_run(root_mount_path, ["apt-get", "update"])
        chroot_run(
            root_mount_path,
            ["DEBIAN_FRONTEND=noninteractive", "apt-get", "install", "-y", *names],
        )
    else:
        raise LimError("Package manager not supported.")
