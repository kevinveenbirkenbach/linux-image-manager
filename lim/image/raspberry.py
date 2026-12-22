from pathlib import Path

from lim.core import device as device_module
from lim.core import fsutil, ui
from lim.core.errors import LimError
from lim.image.acquire import retroflag
from lim.image.plan import ImagePlan
from lim.image.security import accounts
from lim.image.security.encryption import configure_encryption
from lim.image.security.tang.options import TangOptions
from lim.image.session import ImageSession, chroot_run
from lim.packages import install_packages, refresh_apt_lists


def _ensure_image_mounted(session: ImageSession) -> None:
    ui.info("Start regular mounting procedure...")
    if device_module.is_mounted(session.boot_partition_path):
        ui.info(f"{session.boot_partition_path} is allready mounted...")
    elif device_module.is_mounted(session.root_mapper_path):
        ui.info(f"{session.root_mapper_path} is allready mounted...")
    else:
        session.decrypt_root()
        session.mount_partitions()
    if session.boot_partition_uuid is None:
        session.read_partition_uuids()


def _seed_boot_uuid(session: ImageSession) -> None:
    fstab_path = session.root_mount_path / "etc/fstab"
    fsutil.refuse_symlinks(session.root_mount_path, fstab_path)
    if "/dev/mmcblk0p1" not in fstab_path.read_text():
        ui.info(f"{fstab_path} does not reference /dev/mmcblk0p1. Skipping UUID seeding.")
        return
    ui.info(f"Seeding UUID to {fstab_path} to avoid path conflicts...")
    fsutil.replace_in_file("/dev/mmcblk0p1", f"UUID={session.boot_partition_uuid}", fstab_path)
    ui.info(f"Content of {fstab_path}:{fstab_path.read_text()}")


def _configure_hostname(root: Path) -> None:
    hostname_path = root / "etc/hostname"
    fsutil.refuse_symlinks(root, hostname_path)
    hostname = ui.ask("Type in the hostname (leave empty to skip): ")
    if hostname:
        hostname_path.write_text(hostname + "\n")
    else:
        hostname = hostname_path.read_text().strip()
        ui.info("No hostname change requested, skipped hostname change...")
    ui.info(f"Used hostname is: {hostname}")


def _update_system(plan: ImagePlan, root: Path) -> None:
    if not ui.confirm("Should the system be updated?"):
        return
    ui.info("Updating system...")
    if plan.distribution in ("arch", "manjaro"):
        chroot_run(root, ["pacman", "--noconfirm", "-Syyu"])
    elif plan.distribution in ("moode", "retropie", "raspios"):
        refresh_apt_lists(root)
        chroot_run(
            root,
            [
                "DEBIAN_FRONTEND=noninteractive",
                "apt-get",
                "-y",
                "-o",
                "Dpkg::Options::=--force-confdef",
                "-o",
                "Dpkg::Options::=--force-confold",
                "upgrade",
            ],
        )
    else:
        ui.warning(
            f'System update for operation system "{plan.distribution}" '
            "is not supported yet. Skipped."
        )


def _run_retropie_procedures(session: ImageSession, public_key_path: str) -> None:
    if public_key_path:
        (session.boot_mount_path / "ssh").write_text("\n")
    if not ui.confirm("Should the RetroFlag specific procedures be executed?"):
        return
    ui.info("Executing RetroFlag specific procedures...")
    retroflag.install_shutdown_script(session)


def ask_public_key(*, required: bool) -> str:
    public_key_path = ui.ask(
        "Enter the path to the SSH key to be added to the image (default: none):"
    )
    if required and not public_key_path:
        raise LimError(
            "The encrypted system is unlocked over SSH, so it needs your public key; "
            "run again and enter its path."
        )
    return public_key_path


def _configure_users_and_keys(session: ImageSession, public_key_path: str) -> Path:
    root = session.root_mount_path
    ui.info("Define target paths...")
    default_username, target_username = accounts.select_target_user(root)
    renamed = default_username != target_username
    target_user_ssh_folder = root / "home" / target_username / ".ssh"
    target_authorized_keys = target_user_ssh_folder / "authorized_keys"

    if ui.confirm(f"Should the {target_username} have sudo rights? "):
        accounts.configure_sudoers(root, target_username)

    if public_key_path:
        accounts.configure_ssh_key(
            public_key_path, root, target_user_ssh_folder, target_authorized_keys
        )
    else:
        ui.info("Skipped SSH-key copying..")

    ui.info("Start chroot procedures...")
    session.mount_chroot_binds()
    session.copy_qemu()
    session.copy_resolv_conf()

    chroot_user_home = f"/home/{target_username}/"
    if renamed:
        ui.info("Delete old user and create new user")
        owner = f"{target_username}:{target_username}"
        for argv in (
            ["userdel", "-r", default_username],
            ["useradd", "-m", "-d", chroot_user_home, "-s", "/bin/bash", target_username],
            ["chown", "-R", owner, chroot_user_home],
        ):
            chroot_run(root, argv, error_msg="Failed to delete old user and create new user")

    if public_key_path:
        ui.info("Chroot to set ownership...")
        chroot_run(
            root,
            ["chown", "-vR", f"{target_username}:{target_username}", f"{chroot_user_home}.ssh"],
        )

    accounts.change_passwords(root, target_username)
    return target_authorized_keys


def configure_raspberry_image(
    plan: ImagePlan, session: ImageSession, public_key_path: str, tang: TangOptions
) -> None:
    _ensure_image_mounted(session)
    root = session.root_mount_path
    _seed_boot_uuid(session)

    target_authorized_keys = _configure_users_and_keys(session, public_key_path)

    _configure_hostname(root)

    if plan.distribution in ("arch", "manjaro"):
        ui.info("Populating keys...")
        chroot_run(root, ["pacman-key", "--init"])
        chroot_run(root, ["pacman-key", "--populate", "archlinuxarm"])

    _update_system(plan, root)

    ui.info(f"Installing software for filesystem {plan.root_filesystem}...")
    if plan.root_filesystem == "btrfs":
        install_packages(plan.distribution, root, "btrfs-progs")
    else:
        ui.info("Skipped.")

    if plan.encrypt_system:
        configure_encryption(plan, session, target_authorized_keys, tang)

    ui.info("Running system specific procedures...")
    if plan.distribution == "retropie":
        _run_retropie_procedures(session, public_key_path)
