import re
import shlex
from pathlib import Path

from lim import catalog, config
from lim.core import fsutil, runner, ui
from lim.core.errors import LimError
from lim.image import session as image_session
from lim.image.initramfs import keygen
from lim.image.initramfs.base import InitramfsBackend
from lim.image.plan import ImagePlan

MKINITCPIO_HOOKS_PREFIX = (
    "base udev autodetect microcode modconf kms keyboard keymap consolefont block"
)
MKINITCPIO_HOOKS_SUFFIX = "filesystems fsck"
MKINITCPIO_CONF_PATH = "etc/mkinitcpio.conf"
DROPBEAR_KEY_TYPES = ("ecdsa", "rsa")
_ACTIVE_HOOKS = re.compile(r"^[ \t]*HOOKS=\(([^)]*)\)", re.MULTILINE)
_DROPBEAR_TOKEN = re.compile(r"(?<!\S)([\"']?)dropbear\1(?!\S)")
_CONTINUATION = re.compile(r"^([^#\n]*)\\\n", re.MULTILINE)


def _last_active_hooks(text: str) -> re.Match[str] | None:
    hooks = list(_ACTIVE_HOOKS.finditer(text))
    return hooks[-1] if hooks else None


def _hooks(array: re.Match[str], path: Path) -> list[str]:
    try:
        return shlex.split(_CONTINUATION.sub(r"\1", array.group(1)), comments=True)
    except ValueError as exc:
        raise LimError(f"Cannot parse the active HOOKS array in {path}: {exc}") from exc


def _active_dropbear(hooks: str) -> re.Match[str] | None:
    for match in _DROPBEAR_TOKEN.finditer(hooks):
        if "#" not in hooks[hooks.rfind("\n", 0, match.start()) + 1 : match.start()]:
            return match
    return None


class MkinitcpioBackend(InitramfsBackend):
    def luks_package_collection(self) -> str:
        return "server/luks"

    def authorized_keys_path(self, root: Path) -> Path:
        return root / "etc/dropbear/root_key"

    def install_authorized_key(self, root: Path, authorized_keys: Path) -> None:
        ui.info(f"Adding {authorized_keys} to dropbear...")
        runner.run(
            ["cp", "-v", str(authorized_keys), str(self.authorized_keys_path(root))], sudo=True
        )

    def tor_package_collection(self) -> str:
        return "server/tor"

    def tor_files(self, root: Path) -> tuple[tuple[Path, Path, str], ...]:
        source_dir = config.CONFIGURATION_PATH / "initcpio"
        return (
            (source_dir / "install", root / "etc/initcpio/install/tor", "0644"),
            (source_dir / "hook", root / "etc/initcpio/hooks/tor", "0644"),
            (source_dir / "torrc", root / keygen.TORRC_STAGING_PATH, "0644"),
        )

    def tor_boot_enabled(self, root: Path) -> bool:
        mkinitcpio_path = root / MKINITCPIO_CONF_PATH
        fsutil.refuse_symlinks(root, mkinitcpio_path)
        if not mkinitcpio_path.is_file():
            return False
        array = _last_active_hooks(mkinitcpio_path.read_text())
        return array is not None and "tor" in _hooks(array, mkinitcpio_path)

    def enable_tor_boot(self, root: Path, _boot: Path) -> None:
        mkinitcpio_path = root / MKINITCPIO_CONF_PATH
        fsutil.refuse_symlinks(root, mkinitcpio_path)
        text = mkinitcpio_path.read_text()
        array = _last_active_hooks(text)
        if array is None:
            raise LimError(f"No active HOOKS array in {mkinitcpio_path}.")
        if "tor" in _hooks(array, mkinitcpio_path):
            return
        dropbear = _active_dropbear(array.group(1))
        if dropbear is None:
            raise LimError(f"The active HOOKS array in {mkinitcpio_path} has no dropbear hook.")
        ui.info(f"Adding the tor hook to {mkinitcpio_path}...")
        position = array.start(1) + dropbear.start()
        mkinitcpio_path.write_text(f"{text[:position]}tor {text[position:]}")

    def rebuild_initramfs(self, root: Path) -> None:
        ui.info("Rebuilding mkinitcpio...")
        image_session.chroot_run(root, ["mkinitcpio", "-vP"])

    def rotate_host_keys(self, root: Path) -> None:
        ui.warning(
            "mkinitcpio's dropbear reuses the OpenSSH host keys: rotating them changes the "
            "host key of the booted system too; re-pin it on every client."
        )
        for relative in self.shared_host_key_paths():
            key = root / relative
            fsutil.refuse_symlinks(root, key)
            key.unlink(missing_ok=True)
        for kind in DROPBEAR_KEY_TYPES:
            image_session.chroot_run(
                root,
                ["ssh-keygen", "-q", "-t", kind, "-N", "", "-f", f"/etc/ssh/ssh_host_{kind}_key"],
            )

    def shared_host_key_paths(self) -> tuple[str, ...]:
        return tuple(
            f"etc/ssh/ssh_host_{kind}_key{suffix}"
            for kind in DROPBEAR_KEY_TYPES
            for suffix in ("", ".pub")
        )

    def package_family(self) -> str:
        return "arch"

    def unlock_command(self) -> str:
        return ""

    def register_encrypted_root(
        self, plan: ImagePlan, session: image_session.ImageSession, root: Path
    ) -> None:
        fstab_path = root / "etc/fstab"
        fstab_line = (
            f"UUID={session.root_partition_uuid}  / {plan.root_filesystem}"
            "    defaults,noatime  0  1"
        )
        ui.info(f"Configuring {fstab_path}...")
        fsutil.ensure_line_in_file(fstab_line, fstab_path)
        ui.info(f"Content of {fstab_path}:{fstab_path.read_text()}")

        crypttab_path = root / "etc/crypttab"
        crypttab_line = f"{session.root_mapper_name} UUID={session.root_partition_uuid} none luks"
        ui.info(f"Configuring {crypttab_path}...")
        fsutil.ensure_line_in_file(crypttab_line, crypttab_path)
        ui.info(f"Content of {crypttab_path}:{crypttab_path.read_text()}")

    def configure_initramfs(self, plan: ImagePlan, root: Path) -> None:
        mkinitcpio_path = root / MKINITCPIO_CONF_PATH
        ui.info(f"Configuring {mkinitcpio_path}...")
        additional_modules = catalog.mkinitcpio_modules_by_rpi().get(plan.raspberry_pi_version)
        if additional_modules is None:
            ui.warning(f"Version {plan.raspberry_pi_version} isn't supported.")
            additional_modules = ""
        modules = f"g_cdc usb_f_acm usb_f_ecm {additional_modules} g_ether".replace("  ", " ")
        fsutil.replace_in_file("MODULES=()", f"MODULES=({modules})", mkinitcpio_path)
        fsutil.replace_in_file("BINARIES=()", "BINARIES=(/usr/lib/libgcc_s.so.1)", mkinitcpio_path)
        tor_hook = "tor " if plan.tor_unlock else ""
        fsutil.replace_in_file(
            f"HOOKS=({MKINITCPIO_HOOKS_PREFIX} {MKINITCPIO_HOOKS_SUFFIX})",
            f"HOOKS=({MKINITCPIO_HOOKS_PREFIX} sleep netconf {tor_hook}dropbear "
            f"encryptssh {MKINITCPIO_HOOKS_SUFFIX})",
            mkinitcpio_path,
        )
        ui.info(f"Content of {mkinitcpio_path}:{mkinitcpio_path.read_text()}")
        ui.info("Generating mkinitcpio...")
        image_session.chroot_run(root, ["ssh-keygen", "-A"])
        image_session.chroot_run(root, ["mkinitcpio", "-vP"])

    def host_public_keys(self, root: Path) -> list[str]:
        paths = (root / f"etc/ssh/ssh_host_{kind}_key.pub" for kind in DROPBEAR_KEY_TYPES)
        return [path.read_text().strip() for path in paths if path.is_file()]

    def configures_boot(self, plan: ImagePlan) -> bool:
        return bool(plan.raspberry_pi_version)

    def configure_bootloader(
        self, plan: ImagePlan, session: image_session.ImageSession, root: Path
    ) -> None:
        cryptdevice = (
            f"cryptdevice=UUID={session.root_partition_uuid}:{session.root_mapper_name} "
            f"root={session.root_mapper_path}"
        )
        boot_txt_path = session.boot_mount_path / "boot.txt"
        if boot_txt_path.is_file():
            ui.info(f"Configuring {boot_txt_path}...")
            hostname = (root / "etc/hostname").read_text().strip()
            fsutil.replace_in_file("part uuid ${devtype} ${devnum}:2 uuid", "", boot_txt_path)
            fsutil.replace_in_file(
                "setenv bootargs console=ttyS1,115200 console=tty0 root=PARTUUID=${uuid} "
                'rw rootwait smsc95xx.macaddr="${usbethaddr}"',
                f"setenv bootargs console=ttyS1,115200 console=tty0 "
                f"ip=::::{hostname}:eth0:dhcp {cryptdevice} rw rootwait "
                'smsc95xx.macaddr="${usbethaddr}" net.ifnames=0 biosdevname=0',
                boot_txt_path,
            )
            ui.info(f"Content of {boot_txt_path}:{boot_txt_path.read_text()}")
            ui.info("Generating...")
            image_session.chroot_run(root, ["env", "-C", "/boot", "./mkscr"])
        else:
            cmdline_txt_path = session.boot_mount_path / "cmdline.txt"
            ui.info(f"Configuring {cmdline_txt_path}...")
            hostname = (root / "etc/hostname").read_text().strip()
            fsutil.replace_in_file(
                "root=/dev/mmcblk0p2",
                f"{cryptdevice} rootfstype={plan.root_filesystem} "
                f"ip=::::{hostname}:eth0:dhcp net.ifnames=0 biosdevname=0",
                cmdline_txt_path,
            )
            ui.info(f"Content of {cmdline_txt_path}:{cmdline_txt_path.read_text()}")
