import sys
import tempfile
import time
from pathlib import Path

from lim import config
from lim.core import device as device_module
from lim.core import fsutil, luks, readonly, runner, system, ui
from lim.core.device import Device
from lim.core.errors import LimError
from lim.image import crossarch

CHROOT_BINDS = ("dev", "sys", "proc", "dev/pts")
QEMU_SOURCE = Path("/usr/bin/qemu-arm-static")
PACMAN_KEYRING = "/etc/pacman.d/gnupg"
AGENT_EXIT_SECONDS = 10
AGENT_POLL_SECONDS = 0.05
CHROOT_SCRIPTS_PATH = config.CONFIGURATION_PATH / "chroot"
_PATH_WITH_SBIN = "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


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
        self.opened_root_mapping = False
        self.luks_passphrase: str | None = None
        self.boot_partition_uuid: str | None = None
        self.root_partition_uuid: str | None = None
        self.mounted_binds: list[tuple[str, str]] = []
        self.stays_open = False

    def make_working_folder(self) -> None:
        self.working_folder = Path(tempfile.mkdtemp(prefix="linux-image-manager-"))

    def make_mount_folders(self) -> None:
        if self.working_folder is None:
            self.make_working_folder()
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
        ui.info(f"Unlocking {self.root_partition_path}...")
        mapped_before = Path(self.root_mapper_path).exists()
        try:
            runner.run(
                ["cryptsetup", *flags, "luksOpen", self.root_partition_path, self.root_mapper_name],
                input_text=self.luks_passphrase and f"{self.luks_passphrase}\n",
                sudo=True,
                error_msg=f"{self.root_partition_path} was not unlocked. {luks.NO_KEY_FOUND}",
            )
            self.opened_root_mapping = True
        except LimError:
            raise
        except BaseException:
            self.opened_root_mapping = Path(self.root_mapper_path).exists() and not mapped_before
            raise

    def decrypt_root(self) -> None:
        self._open_root([])

    def decrypt_root_read_only(self) -> None:
        self._open_root(["--readonly"])

    def _mount(self, boot_options: list[str], root_options: list[str]) -> None:
        if self.boot_mount_path is None:
            raise LimError("Mount folders are not prepared yet.")
        ui.info("Mounting the boot and the root partition...")
        runner.run(
            ["mount", *boot_options, self.boot_partition_path, str(self.boot_mount_path)],
            sudo=True,
        )
        runner.run(
            ["mount", *root_options, self.root_mapper_path, str(self.root_mount_path)],
            sudo=True,
        )
        self.read_partition_uuids()

    def mount_partitions(self) -> None:
        self._mount([], [])

    def mount_partitions_read_only(self) -> None:
        self._mount(
            ["-o", readonly.read_only_mount_options(self.boot_partition_path)],
            ["-o", readonly.read_only_mount_options(self.root_mapper_path)],
        )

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
        ui.info("Preparing the image to run its own programs...")
        binds = self._bind_targets()
        for _, target in binds:
            fsutil.refuse_symlinks(self.root_mount_path, Path(target))
        self.mounted_binds = binds
        for source, target in binds:
            runner.run(["mount", "--bind", source, target], sudo=True)

    def _runs_its_programs(self) -> bool:
        probe = ["chroot", str(self.root_mount_path), "/usr/bin/env"]
        return runner.succeeds(probe, sudo=True)

    def offer_qemu(self) -> None:
        if not self._runs_its_programs():
            crossarch.ensure_ready(crossarch.image_architecture(self.root_mount_path))

    def copy_qemu(self) -> None:
        if self._runs_its_programs():
            return
        if QEMU_SOURCE.is_file():
            target = self.root_mount_path / "usr/bin" / QEMU_SOURCE.name
            fsutil.refuse_symlinks(self.root_mount_path, target)
            runner.run(["cp", str(QEMU_SOURCE), str(target)], sudo=True)
        if not self._runs_its_programs():
            raise LimError(
                f"This machine cannot run the programs on {self.root_partition_path}. Install "
                "qemu-user-static with binfmt, then start again."
            )

    def copy_resolv_conf(self) -> None:
        fsutil.refuse_symlinks(self.root_mount_path, self.root_mount_path / "etc")
        etc = f"{self.root_mount_path}/etc/"
        copied = runner.run(
            ["cp", "--remove-destination", "/etc/resolv.conf", etc], sudo=True, check=False
        )
        if copied.returncode != 0:
            ui.warning("/etc/resolv.conf was not copied, so the image may find no network.")

    def _end_pacman_agent(self) -> None:
        root = self.root_mount_path
        if not system.processes_rooted_in(root):
            return
        ui.info("Ending pacman's gpg-agent and waiting for what still runs in the image...")
        gpgconf = ["gpgconf", "--homedir", PACMAN_KEYRING, "--kill", "all"]
        runner.run_at_most(AGENT_EXIT_SECONDS, ["chroot", str(root), *gpgconf], sudo=True)
        deadline = time.monotonic() + AGENT_EXIT_SECONDS
        while system.processes_rooted_in(root) and time.monotonic() < deadline:
            time.sleep(AGENT_POLL_SECONDS)

    def _umount(self, path: str, *, lazy: bool = False) -> None:
        if not fsutil.may_be_mounted(Path(path)):
            return
        flags = ["-l"] if lazy else []
        if runner.run(["umount", *flags, path], sudo=True, check=False).returncode != 0:
            self.stays_open = True
            ui.warning(f"{path} is still mounted; unmount it before you unplug the disk.")

    def _rmdir(self, path: Path | None) -> None:
        if path is None:
            return
        if runner.run(["rmdir", str(path)], sudo=True, check=False).returncode != 0:
            ui.warning(f"The empty folder {path} could not be removed.")

    @system.unstoppable()
    def destructor(self) -> None:
        ui.info("Cleaning up...")
        root = self.root_mount_path
        if root is not None:
            self._end_pacman_agent()
            for _, target in reversed(self.mounted_binds):
                self._umount(target, lazy=target.startswith(f"{root}/dev"))
            self.mounted_binds = []
            self._umount(str(root))
        if self.boot_mount_path is not None:
            self._umount(str(self.boot_mount_path))
        self._rmdir(self.root_mount_path)
        self._rmdir(self.boot_mount_path)
        self._rmdir(self.working_folder)
        if self.opened_root_mapping and self.root_mapper_name:
            close = ["cryptsetup", "luksClose", self.root_mapper_name]
            if runner.run(close, sudo=True, check=False).returncode != 0:
                self.stays_open = True
                ui.warning(
                    f"The disk is still unlocked; lock it: cryptsetup close {self.root_mapper_name}"
                )
        if self.stays_open and isinstance(sys.exc_info()[1], SystemExit | None):
            problem = LimError(
                f"The work is done, but {self.device.path} is still mounted or unlocked. Do what "
                "the warnings above say before you unplug it."
            )
            ui.failure(problem)
            raise problem


def in_chroot(root_mount_path: Path | str, argv: list[str]) -> list[str]:
    return ["chroot", str(root_mount_path), "/usr/bin/env", _PATH_WITH_SBIN, *argv]


def chroot_run(
    root_mount_path: Path | str,
    argv: list[str],
    *,
    input_text: str | None = None,
    error_msg: str | None = None,
) -> None:
    runner.run(
        in_chroot(root_mount_path, argv),
        input_text=ui.no_piped_answers() if input_text is None else input_text,
        sudo=True,
        error_msg=error_msg,
    )


def chroot_output(root_mount_path: Path | str, argv: list[str]) -> str:
    return runner.output(in_chroot(root_mount_path, argv), sudo=True)


def chroot_script(
    root_mount_path: Path | str, name: str, *arguments: str, error_msg: str | None = None
) -> None:
    chroot_run(
        root_mount_path,
        ["/bin/bash", "-s", "--", *arguments],
        input_text=(CHROOT_SCRIPTS_PATH / name).read_text(),
        error_msg=error_msg,
    )
