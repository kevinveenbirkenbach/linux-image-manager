import contextlib
import re
from pathlib import Path

from lim import config
from lim.core import fsutil, runner, ui
from lim.core.errors import LimError
from lim.image.initramfs import keygen, transport
from lim.image.initramfs.base import InitramfsBackend
from lim.image.plan import ImagePlan
from lim.image.security import hostkeys
from lim.image.session import ImageSession, chroot_run
from lim.storage import tables

_NTP_SERVER_IP = "162.159.200.123"
_DROPBEAR_KEY_DIRS = ("etc/dropbear/initramfs", "etc/dropbear-initramfs")
_DROPBEAR_KEY_KINDS = ("ed25519", "ecdsa", "rsa")
_WITHOUT_INITRAMFS = ("retropie",)
_RETAINED_SUFFIXES = (".bak", ".dpkg-bak", ".dpkg-old", ".old-dkms")
INITRAMFS_CONF_PATH = "etc/initramfs-tools/initramfs.conf"
INITRAMFS_UMASK_LINE = "UMASK=0077"
_TOUCHES_UMASK = re.compile(r"(?![ \t]*#).*\bUMASK\b")
_PLAIN_SETTING = r"""[ \t]*\w+=(?:[^\s"'`\\$;&|()<>]*|"[^"`\\$]*"|'[^']*')(?=[ \t]|$)"""
_PLAIN_LINE = re.compile(rf"((?:{_PLAIN_SETTING})?)[ \t]*(?:#.*)?")
REGENERATE_HOST_KEYS_UNIT = "regenerate_ssh_host_keys.service"
_ROOT_ENTRY = re.compile(r"^-(?:\S+\s+){4}[1-9]\d*\s.*\scryptroot/crypttab$")
EVERY_MODEL = "[all]"
USE_INITRAMFS = "auto_initramfs=1"


def _create_or_update(root: Path) -> None:
    with contextlib.suppress(LimError):
        chroot_run(root, ["update-initramfs", "-c", "-k", "all"])
        return
    chroot_run(root, ["update-initramfs", "-u", "-k", "all"])


def _enable_for_every_model(config_txt: Path) -> None:
    text = config_txt.read_text()
    section = EVERY_MODEL
    for line in map(str.strip, text.splitlines()):
        if line.startswith("["):
            section = line
        elif (section, line) == (EVERY_MODEL, USE_INITRAMFS):
            return
    config_txt.write_text(f"{text.rstrip()}\n{EVERY_MODEL}\n{USE_INITRAMFS}\n")


def _umask_settings(text: str) -> list[str]:
    lines = text.split("\n")
    plain = [match[1] for line in lines if (match := _PLAIN_LINE.fullmatch(line))]
    settings = plain if len(plain) == len(lines) else lines
    return [line.removesuffix("\r") for line in settings if _TOUCHES_UMASK.match(line)]


class InitramfsToolsBackend(InitramfsBackend):
    def luks_package_collection(self) -> str:
        return "server/luks-debian"

    def authorized_keys_path(self, root: Path) -> Path:
        return root / "etc/dropbear/initramfs/authorized_keys"

    def install_authorized_key(self, root: Path, authorized_keys: Path) -> None:
        target = self.authorized_keys_path(root)
        ui.info(f"Adding {authorized_keys} to {target}...")
        self.install_files(root, ((authorized_keys, target, "0600"),))

    def tor_files(self, root: Path) -> tuple[tuple[Path, Path, str], ...]:
        source_dir = config.CONFIGURATION_PATH / "initramfs-tools"
        return (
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
        )

    def tang_hook_files(self, root: Path) -> tuple[transport.Placement, ...]:
        source_dir = transport.TANG_SOURCE_DIR / "initramfs-tools"
        scripts = root / "etc/initramfs-tools/scripts"
        return (
            (
                source_dir / "hook",
                root / "etc/initramfs-tools/hooks" / transport.TRANSPORT_HOOK,
                "0755",
            ),
            (source_dir / "premount", scripts / "init-premount" / transport.TRANSPORT_HOOK, "0755"),
            (source_dir / "bottom", scripts / "init-bottom" / transport.TRANSPORT_HOOK, "0755"),
            (source_dir / "unlock", scripts / "init-premount" / transport.UNLOCK_HOOK, "0755"),
        )

    def tang_package_collection(self) -> str:
        return "server/tang-debian"

    def tor_package_collection(self) -> str:
        return "server/tor-debian"

    def enable_tor_boot(self, _root: Path, boot: Path) -> None:
        cmdline_txt = boot / "cmdline.txt"
        fsutil.refuse_symlinks(boot, cmdline_txt)
        if not cmdline_txt.is_file():
            ui.warning(
                f"No {cmdline_txt}; add tor_ntp={_NTP_SERVER_IP} to the kernel command line."
            )
            return
        text = cmdline_txt.read_text(errors="surrogateescape").strip()
        if "tor_ntp=" in text:
            return
        ui.info(f"Adding tor_ntp to {cmdline_txt}...")
        line = f"{text} tor_ntp={_NTP_SERVER_IP}\n"
        tables.write(cmdline_txt, line)

    def rebuild_initramfs(self, root: Path) -> None:
        ui.info("Rebuilding the Debian initramfs (update-initramfs)...")
        chroot_run(root, ["update-initramfs", "-u", "-k", "all"])

    def rotate_host_keys(self, root: Path) -> None:
        key_dirs = [root / key_dir for key_dir in _DROPBEAR_KEY_DIRS if (root / key_dir).is_dir()]
        if not key_dirs:
            raise LimError(f"No dropbear initramfs key directory in {root}.")
        for key_dir in key_dirs:
            for kind in _DROPBEAR_KEY_KINDS:
                key = key_dir / f"dropbear_{kind}_host_key"
                fsutil.refuse_symlinks(root, key)
                key.unlink(missing_ok=True)
                key.with_name(f"{key.name}.pub").unlink(missing_ok=True)
                chroot_run(root, ["dropbearkey", "-t", kind, "-f", f"/{key.relative_to(root)}"])

    def package_family(self) -> str:
        return "raspios"

    def unlock_command(self) -> str:
        return "cryptroot-unlock"

    def initramfs_lister(self) -> list[str]:
        return ["lsinitramfs", "-l"]

    def root_entries(self) -> dict[str, re.Pattern[str]]:
        return {"the encrypted root in cryptroot/crypttab": _ROOT_ENTRY}

    def initramfs_images(self, root: Path, boot: Path) -> list[Path]:
        found = {*(root / "boot").glob("initrd.img-*"), *boot.glob("initramfs*")}
        return sorted(path for path in found if not path.name.endswith(_RETAINED_SUFFIXES))

    def register_encrypted_root(self, plan: ImagePlan, session: ImageSession, root: Path) -> None:
        fstab_path, crypttab_path = root / "etc/fstab", root / "etc/crypttab"
        for path in (fstab_path, crypttab_path):
            fsutil.refuse_symlinks(root, path)
        fstab_line = (
            f"/dev/mapper/{session.root_mapper_name}  /  {plan.root_filesystem}"
            "  defaults,noatime  0  1"
        )
        ui.info(f"Configuring {fstab_path}...")
        fsutil.drop_fstab_mount("/", fstab_path)
        fsutil.ensure_line_in_file(fstab_line, fstab_path)

        crypttab_line = (
            f"{session.root_mapper_name} UUID={session.root_partition_uuid} none luks,initramfs"
        )
        ui.info(f"Configuring {crypttab_path}...")
        fsutil.ensure_line_in_file(crypttab_line, crypttab_path)

    def configure_initramfs(self, _plan: ImagePlan, root: Path) -> None:
        fsutil.refuse_symlinks(root, root / INITRAMFS_CONF_PATH)
        fsutil.ensure_line_in_file(INITRAMFS_UMASK_LINE, root / INITRAMFS_CONF_PATH)
        ui.info("Generating the sshd host keys and keeping them at first boot...")
        hostkeys.generate_system_keys(root)
        chroot_run(root, ["systemctl", "mask", REGENERATE_HOST_KEYS_UNIT])

    def private_image_config(self, root: Path) -> dict[Path, str]:
        path = root / INITRAMFS_CONF_PATH
        fsutil.refuse_symlinks(root, path)
        if not path.is_file():
            return {}
        text = fsutil.read_exact(path)
        if _umask_settings(text)[-1:] == [INITRAMFS_UMASK_LINE]:
            return {path: text}
        return {path: "\n".join([text.removesuffix("\n"), INITRAMFS_UMASK_LINE, ""])}

    def create_initramfs(self, root: Path) -> None:
        ui.info("Regenerating the Debian initramfs (update-initramfs)...")
        _create_or_update(root)
        kernels = [path.name.removeprefix("vmlinuz-") for path in root.glob("boot/vmlinuz-*")]
        bare = [
            name
            for name in kernels
            if not name.endswith(_RETAINED_SUFFIXES)
            and not (root / f"boot/initrd.img-{name}").exists()
        ]
        if bare:
            raise LimError(
                f"update-initramfs built no initramfs for {', '.join(sorted(bare))}; "
                "a device that starts with it could not be unlocked."
            )

    def configures_boot(self, plan: ImagePlan) -> bool:
        return plan.distribution not in _WITHOUT_INITRAMFS

    def configure_bootloader(self, plan: ImagePlan, session: ImageSession, root: Path) -> None:
        hostname = (root / "etc/hostname").read_text().strip()
        boot = session.boot_mount_path
        config_txt, cmdline_txt = boot / "config.txt", boot / "cmdline.txt"
        for path in (config_txt, cmdline_txt):
            fsutil.refuse_symlinks(boot, path)

        if config_txt.is_file():
            ui.info(f"Enabling an initramfs in {config_txt}...")
            _enable_for_every_model(config_txt)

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
        ui.info(f"Content of {cmdline_txt}:\n{cmdline_txt.read_text()}")

    def host_key_paths(self) -> tuple[str, ...]:
        return tuple(
            f"{key_dir}/dropbear_{kind}_host_key"
            for key_dir in _DROPBEAR_KEY_DIRS
            for kind in _DROPBEAR_KEY_KINDS
        )

    def host_public_keys(self, root: Path) -> list[str]:
        printed = [
            runner.output(["chroot", str(root), "dropbearkey", "-y", "-f", f"/{path}"], sudo=True)
            for path in self.host_key_paths()
            if (root / path).is_file()
        ]
        return [
            line
            for text in printed
            for line in text.splitlines()
            if line.startswith(("ssh-", "ecdsa-"))
        ]
