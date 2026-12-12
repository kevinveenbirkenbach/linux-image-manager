import re
from pathlib import Path

from lim import config, packages
from lim.core import fsutil, runner, ui
from lim.core.errors import LimError
from lim.image.initramfs import keygen
from lim.image.initramfs.base import InitramfsBackend
from lim.image.plan import ImagePlan
from lim.image.session import ImageSession, chroot_run, install_packages

_NTP_SERVER_IP = "162.159.200.123"
_DROPBEAR_KEY_DIRS = ("etc/dropbear/initramfs", "etc/dropbear-initramfs")
INITRAMFS_CONF_PATH = "etc/initramfs-tools/initramfs.conf"
INITRAMFS_UMASK_LINE = "UMASK=0077"


class InitramfsToolsBackend(InitramfsBackend):
    def luks_package_collection(self) -> str:
        return "server/luks-debian"

    def install_authorized_key(self, root: Path, authorized_keys: Path) -> None:
        target = root / "etc/dropbear/initramfs/authorized_keys"
        ui.info(f"Adding {authorized_keys} to {target}...")
        runner.run(
            ["install", "-D", "-m", "0600", str(authorized_keys), str(target)],
            sudo=True,
        )

    def install_tor_unlock(self, plan: ImagePlan, root: Path) -> str:
        ui.info("Setting up remote unlock via Tor onion service (initramfs-tools)...")
        install_packages(
            plan.distribution, root, " ".join(packages.get_packages("server/tor-debian"))
        )
        source_dir = config.CONFIGURATION_PATH / "initramfs-tools"
        return self.install_tor_files(
            root,
            (
                (source_dir / "hook", root / "etc/initramfs-tools/hooks/tor", "0755"),
                (
                    source_dir / "premount",
                    root / "etc/initramfs-tools/scripts/init-premount/tor",
                    "0755",
                ),
                (
                    source_dir / "bottom",
                    root / "etc/initramfs-tools/scripts/init-bottom/tor",
                    "0755",
                ),
                (source_dir / "torrc", root / keygen.TORRC_STAGING_PATH, "0644"),
            ),
        )

    def register_encrypted_root(self, plan: ImagePlan, session: ImageSession, root: Path) -> None:
        fstab_path = root / "etc/fstab"
        fstab_line = (
            f"/dev/mapper/{session.root_mapper_name}  /  {plan.root_filesystem}"
            "  defaults,noatime  0  1"
        )
        ui.info(f"Configuring {fstab_path}...")
        fsutil.drop_fstab_mount("/", fstab_path)
        fsutil.ensure_line_in_file(fstab_line, fstab_path)

        crypttab_path = root / "etc/crypttab"
        crypttab_line = (
            f"{session.root_mapper_name} UUID={session.root_partition_uuid} none luks,initramfs"
        )
        ui.info(f"Configuring {crypttab_path}...")
        fsutil.ensure_line_in_file(crypttab_line, crypttab_path)

    def configure_initramfs(self, _plan: ImagePlan, root: Path) -> None:
        fsutil.ensure_line_in_file(INITRAMFS_UMASK_LINE, root / INITRAMFS_CONF_PATH)
        ui.info("Regenerating the Debian initramfs (update-initramfs)...")
        try:
            chroot_run(root, ["update-initramfs", "-c", "-k", "all"])
        except LimError:
            chroot_run(root, ["update-initramfs", "-u", "-k", "all"])

    def configures_boot(self, _plan: ImagePlan) -> bool:
        return True

    def configure_bootloader(self, plan: ImagePlan, session: ImageSession, root: Path) -> None:
        hostname = (root / "etc/hostname").read_text().strip()
        boot = session.boot_mount_path

        config_txt = boot / "config.txt"
        if config_txt.is_file():
            ui.info(f"Enabling an initramfs in {config_txt}...")
            fsutil.ensure_line_in_file("auto_initramfs=1", config_txt)

        cmdline_txt = boot / "cmdline.txt"
        ui.info(f"Configuring {cmdline_txt}...")
        text = cmdline_txt.read_text().strip()
        text = re.sub(r"root=\S+", f"root=/dev/mapper/{session.root_mapper_name}", text)
        if "ip=" not in text:
            text = f"{text} ip=::::{hostname}:eth0:dhcp"
        if "net.ifnames=0" not in text:
            text = f"{text} net.ifnames=0"
        if plan.tor_unlock and "tor_ntp=" not in text:
            text = f"{text} tor_ntp={_NTP_SERVER_IP}"
        cmdline_txt.write_text(text + "\n")
        ui.info(f"Content of {cmdline_txt}:{cmdline_txt.read_text()}")

    def host_public_keys(self, root: Path) -> list[str]:
        key_paths = [
            f"{key_dir}/dropbear_{kind}_host_key"
            for key_dir in _DROPBEAR_KEY_DIRS
            for kind in ("ed25519", "ecdsa", "rsa")
        ]
        printed = [
            runner.output(["chroot", str(root), "dropbearkey", "-y", "-f", f"/{path}"], sudo=True)
            for path in key_paths
            if (root / path).is_file()
        ]
        return [
            line
            for text in printed
            for line in text.splitlines()
            if line.startswith(("ssh-", "ecdsa-"))
        ]
