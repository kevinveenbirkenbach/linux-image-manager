from pathlib import Path

from lim import catalog, config, packages
from lim.core import fsutil, runner, ui
from lim.image import session as image_session
from lim.image.initramfs import keygen
from lim.image.initramfs.base import InitramfsBackend
from lim.image.plan import ImagePlan

MKINITCPIO_HOOKS_PREFIX = (
    "base udev autodetect microcode modconf kms keyboard keymap consolefont block"
)
MKINITCPIO_HOOKS_SUFFIX = "filesystems fsck"
DROPBEAR_KEY_TYPES = ("ecdsa", "rsa")


class MkinitcpioBackend(InitramfsBackend):
    def luks_package_collection(self) -> str:
        return "server/luks"

    def install_authorized_key(self, root: Path, authorized_keys: Path) -> None:
        dropbear_root_key_path = root / "etc/dropbear/root_key"
        ui.info(f"Adding {authorized_keys} to dropbear...")
        runner.run(["cp", "-v", str(authorized_keys), str(dropbear_root_key_path)], sudo=True)

    def install_tor_unlock(self, plan: ImagePlan, root: Path) -> str:
        ui.info("Setting up remote unlock via Tor onion service...")
        image_session.install_packages(
            plan.distribution, root, " ".join(packages.get_packages("server/tor"))
        )
        source_dir = config.CONFIGURATION_PATH / "initcpio"
        return self.install_tor_files(
            root,
            (
                (source_dir / "install", root / "etc/initcpio/install/tor", "0644"),
                (source_dir / "hook", root / "etc/initcpio/hooks/tor", "0644"),
                (source_dir / "torrc", root / keygen.TORRC_STAGING_PATH, "0644"),
            ),
        )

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
        mkinitcpio_path = root / "etc/mkinitcpio.conf"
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
