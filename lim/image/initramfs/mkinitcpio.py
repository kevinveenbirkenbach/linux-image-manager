import re
from pathlib import Path

from lim import catalog, config
from lim.core import fsutil, runner, ui
from lim.core.errors import LimError
from lim.image import session as image_session
from lim.image.initramfs import keygen, transport
from lim.image.initramfs.base import InitramfsBackend
from lim.image.initramfs.mkinitcpio_hooks import (
    effective_hooks,
    hook_names,
    insert_hook,
    remove_hook,
    replace_hooks,
)
from lim.image.plan import ImagePlan
from lim.image.security import hostkeys

MKINITCPIO_HOOKS_PREFIX = (
    "base udev autodetect microcode modconf kms keyboard keymap consolefont block"
)
MKINITCPIO_HOOKS_SUFFIX = "filesystems fsck"
DROPBEAR_KEY_TYPES = ("ecdsa", "rsa")
LIBGCC = "/usr/lib/libgcc_s.so.1"
PASSPHRASE_HOOK = re.compile(r"(^|[/ ])(hooks/encrypt(ssh)?|systemd-cryptsetup)$")


class MkinitcpioBackend(InitramfsBackend):
    def luks_package_collection(self) -> str:
        return "server/luks"

    def authorized_keys_path(self, root: Path) -> Path:
        return root / "etc/dropbear/root_key"

    def install_authorized_key(self, root: Path, authorized_keys: Path) -> None:
        target = self.authorized_keys_path(root)
        fsutil.refuse_symlinks(root, target)
        ui.info(f"Adding {authorized_keys} to dropbear...")
        runner.run(["cp", "-v", str(authorized_keys), str(target)], sudo=True)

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
        _, found = effective_hooks(root)
        return found is not None and "tor" in hook_names(found[1], found[0])

    def boot_config_paths(self, root: Path) -> tuple[str, ...]:
        _, found = effective_hooks(root)
        return () if found is None else (str(found[0].relative_to(root)),)

    def enable_tor_boot(self, root: Path, _boot: Path) -> None:
        insert_hook(root, "tor", ("dropbear",))

    def tang_hook_files(self, root: Path) -> tuple[transport.Placement, ...]:
        source_dir = transport.TANG_SOURCE_DIR / "initcpio"
        return (
            (
                source_dir / "install",
                root / "etc/initcpio/install" / transport.TRANSPORT_HOOK,
                "0644",
            ),
            (source_dir / "hook", root / "etc/initcpio/hooks" / transport.TRANSPORT_HOOK, "0644"),
            (
                source_dir / "unlock" / "install",
                root / "etc/initcpio/install" / transport.UNLOCK_HOOK,
                "0644",
            ),
            (
                source_dir / "unlock" / "hook",
                root / "etc/initcpio/hooks" / transport.UNLOCK_HOOK,
                "0644",
            ),
        )

    def tang_package_collection(self) -> str:
        return "server/tang"

    def enable_tang_transport(self, root: Path) -> None:
        insert_hook(root, transport.TRANSPORT_HOOK, ("dropbear", "clevis"))
        insert_hook(root, transport.UNLOCK_HOOK, ("encryptssh",))

    def disable_tang_transport(self, root: Path) -> None:
        for name in (transport.TRANSPORT_HOOK, transport.UNLOCK_HOOK):
            remove_hook(root, name)

    def rebuild_initramfs(self, root: Path) -> None:
        ui.info("Rebuilding the initramfs (mkinitcpio)...")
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

    def host_key_paths(self) -> tuple[str, ...]:
        return self.shared_host_key_paths()

    def package_family(self) -> str:
        return "arch"

    def unlock_command(self) -> str:
        return ""

    def initramfs_lister(self) -> list[str]:
        return ["lsinitcpio"]

    def passphrase_entries(self) -> dict[str, re.Pattern[str]]:
        return {"the hook that asks for the passphrase": PASSPHRASE_HOOK}

    def initramfs_images(self, _root: Path, boot: Path) -> list[Path]:
        return sorted(boot.glob("initramfs-*.img"))

    def register_encrypted_root(
        self, plan: ImagePlan, session: image_session.ImageSession, root: Path
    ) -> None:
        fstab_path, crypttab_path = root / "etc/fstab", root / "etc/crypttab"
        for path in (fstab_path, crypttab_path):
            fsutil.refuse_symlinks(root, path)
        fstab_line = (
            f"/dev/mapper/{session.root_mapper_name}  / {plan.root_filesystem}"
            "    defaults,noatime  0  1"
        )
        ui.info(f"Configuring {fstab_path}...")
        fsutil.drop_fstab_mount("/", fstab_path)
        fsutil.ensure_line_in_file(fstab_line, fstab_path)
        ui.info(f"Content of {fstab_path}:\n{fstab_path.read_text()}")

        crypttab_line = f"{session.root_mapper_name} UUID={session.root_partition_uuid} none luks"
        ui.info(f"Configuring {crypttab_path}...")
        fsutil.ensure_line_in_file(crypttab_line, crypttab_path)
        ui.info(f"Content of {crypttab_path}:\n{crypttab_path.read_text()}")

    def refuse_finished(self, root: Path) -> None:
        _, found = effective_hooks(root)
        if found is not None and "dropbear" in hook_names(found[1], found[0]):
            raise LimError(
                f"{found[0]} already has the dropbear hook, so this system was set up for remote "
                "unlocking before. Change it with lim --type boot-update, or let lim write the "
                "image again."
            )

    def configure_initramfs(self, plan: ImagePlan, root: Path) -> None:
        sources, _ = effective_hooks(root)
        if not sources[0].is_file():
            raise LimError(f"mkinitcpio builds from {sources[0]}, but that file is missing.")
        self.refuse_finished(root)
        last_read = [path for path in sources if path.is_file()][-1]
        tor_hook = "tor " if plan.tor_unlock else ""
        with_hooks = replace_hooks(
            root,
            f"{MKINITCPIO_HOOKS_PREFIX} sleep netconf {tor_hook}dropbear "
            f"encryptssh {MKINITCPIO_HOOKS_SUFFIX}",
        )
        additional_modules = catalog.mkinitcpio_modules_by_rpi().get(plan.raspberry_pi_version)
        if additional_modules is None:
            ui.warning(f"Version {plan.raspberry_pi_version} isn't supported.")
            additional_modules = ""
        modules = f"g_cdc usb_f_acm usb_f_ecm {additional_modules} g_ether".replace("  ", " ")
        for path in dict.fromkeys((with_hooks, last_read)):
            fsutil.ensure_line_in_file(f"MODULES=(${{MODULES[@]}} {modules})", path)
            fsutil.ensure_line_in_file(f"BINARIES=(${{BINARIES[@]}} {LIBGCC})", path)
            ui.info(f"Content of {path}:\n{path.read_text(errors='replace')}")
        hostkeys.generate_system_keys(root)

    def create_initramfs(self, root: Path) -> None:
        self.rebuild_initramfs(root)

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
        boot = session.boot_mount_path
        boot_txt_path, cmdline_txt_path = boot / "boot.txt", boot / "cmdline.txt"
        for path in (boot_txt_path, cmdline_txt_path):
            fsutil.refuse_symlinks(boot, path)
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
            ui.info(f"Content of {boot_txt_path}:\n{boot_txt_path.read_text()}")
            ui.info("Generating the boot script...")
            image_session.chroot_run(root, ["env", "-C", "/boot", "./mkscr"])
        else:
            ui.info(f"Configuring {cmdline_txt_path}...")
            hostname = (root / "etc/hostname").read_text().strip()
            fsutil.replace_in_file(
                "root=/dev/mmcblk0p2",
                f"{cryptdevice} rootfstype={plan.root_filesystem} "
                f"ip=::::{hostname}:eth0:dhcp net.ifnames=0 biosdevname=0",
                cmdline_txt_path,
            )
            ui.info(f"Content of {cmdline_txt_path}:\n{cmdline_txt_path.read_text()}")
