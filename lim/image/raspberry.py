from pathlib import Path

from lim.core import device as device_module
from lim.core import fsutil, system, ui
from lim.image.acquire import questions, retroflag
from lim.image.initramfs import get_backend
from lim.image.plan import ImagePlan, SystemAnswers
from lim.image.security import accounts, publickey
from lim.image.security.encryption import configure_encryption
from lim.image.security.tang.options import TangOptions
from lim.image.session import ImageSession, chroot_run
from lim.packages import (
    APT_DISTRIBUTIONS,
    PACMAN_DISTRIBUTIONS,
    install_packages,
    populate_pacman_keys,
    refresh_apt_lists,
    update_pacman_system,
)


def _ensure_image_mounted(session: ImageSession) -> None:
    if device_module.is_mounted(session.boot_partition_path):
        ui.info(f"{session.boot_partition_path} is mounted already.")
    elif device_module.is_mounted(session.root_mapper_path):
        ui.info(f"{session.root_mapper_path} is mounted already.")
    else:
        session.decrypt_root()
        session.mount_partitions()
    if session.boot_partition_uuid is None:
        session.read_partition_uuids()


def _seed_boot_uuid(session: ImageSession) -> None:
    fstab_path = session.root_mount_path / "etc/fstab"
    fsutil.refuse_symlinks(session.root_mount_path, fstab_path)
    if "/dev/mmcblk0p1" not in fstab_path.read_text():
        return
    source = fsutil.by_uuid(session.boot_partition_uuid, session.boot_partition_path)
    fsutil.replace_in_file("/dev/mmcblk0p1", source, fstab_path)


def _configure_hostname(root: Path, hostname: str) -> None:
    hostname_path = root / "etc/hostname"
    fsutil.refuse_symlinks(root, hostname_path)
    if hostname:
        hostname_path.write_text(f"{hostname}\n")
    ui.info(f"The hostname is {hostname or hostname_path.read_text().strip()}.")


def _update_system(plan: ImagePlan, root: Path) -> None:
    if plan.distribution in PACMAN_DISTRIBUTIONS:
        update_pacman_system(root)
    elif plan.distribution in APT_DISTRIBUTIONS:
        ui.info("Updating the system...")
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
            f"lim cannot update {plan.distribution}, so the system stays as the image has it."
        )


def _run_retropie_procedures(session: ImageSession, answers: SystemAnswers) -> None:
    if answers.public_key_path:
        (session.boot_mount_path / "ssh").write_text("\n")
    if answers.retroflag:
        ui.info("Installing the RetroFlag shutdown script...")
        retroflag.install_shutdown_script(session)


def _ask_public_key(plan: ImagePlan) -> str:
    question = "Path to your SSH public key, such as ~/.ssh/id_ed25519.pub"
    if plan.encrypt_system:
        return str(questions.ask_unlock_key(f"{question} (it unlocks the disk at start):"))
    while True:
        path = questions.ask_public_key(f"{question} (Enter for none):", required=False)
        if path is None:
            return ""
        too_new = publickey.too_new_for(plan.distribution, path.read_text())
        if not too_new:
            return str(path)
        ui.ask_again(
            f"{path} holds {too_new}. The SSH server of {plan.distribution} is older than OpenSSH "
            "8.2 and ignores such a line. A key of ssh-keygen -t ed25519 works there, without "
            "such an option."
        )


def _ask_password(*, required: bool) -> str:
    why = "without a key everybody could try it" if required else "Enter to keep the old ones"
    return ui.ask_new_secret(
        f"New password for root and the login user ({why}):",
        "Repeat the new password:",
        required=required,
    )


def _ask_about_the_case() -> bool:
    has_button = ui.confirm("Is it in a RetroFlag GPi Case with a safe shutdown button?")
    if has_button:
        system.require_tools("wget")
    return has_button


def ask_about_the_system(plan: ImagePlan, *, written: bool) -> SystemAnswers:
    public_key_path = _ask_public_key(plan)
    return SystemAnswers(
        public_key_path=public_key_path,
        rename_user=ui.confirm(
            f"Should the login user of the image be renamed to {accounts.ADMINISTRATOR_USERNAME}?"
        ),
        sudo_rights=ui.confirm("Should the login user have sudo rights?"),
        password=_ask_password(required=written and not public_key_path),
        hostname=questions.ask_hostname(
            "Hostname for the system (Enter to keep the one of the image):", required=False
        ),
        update=ui.confirm("Should the system on the disk be updated too?"),
        retroflag=plan.distribution == "retropie" and _ask_about_the_case(),
    )


def _configure_users_and_keys(session: ImageSession, answers: SystemAnswers) -> Path:
    root = session.root_mount_path
    default_username, target_username = accounts.select_target_user(
        root, rename=answers.rename_user
    )
    renamed = default_username != target_username
    target_user_ssh_folder = root / "home" / target_username / ".ssh"
    target_authorized_keys = target_user_ssh_folder / "authorized_keys"

    if answers.sudo_rights:
        accounts.configure_sudoers(root, target_username)

    if answers.public_key_path:
        accounts.configure_ssh_key(
            answers.public_key_path, root, target_user_ssh_folder, target_authorized_keys
        )

    session.mount_chroot_binds()
    session.copy_qemu()
    session.copy_resolv_conf()

    chroot_user_home = f"/home/{target_username}/"
    if renamed:
        ui.info(f"Replacing the user {default_username} by {target_username}...")
        owner = f"{target_username}:{target_username}"
        for argv in (
            ["userdel", "-r", default_username],
            ["useradd", "-m", "-d", chroot_user_home, "-s", "/bin/bash", target_username],
            ["chown", "-R", owner, chroot_user_home],
        ):
            chroot_run(root, argv, error_msg=f"Replacing {default_username} failed.")

    if answers.public_key_path:
        chroot_run(
            root,
            ["chown", "-R", f"{target_username}:{target_username}", f"{chroot_user_home}.ssh"],
        )
        accounts.let_ssh_take_only_keys(root)

    accounts.change_passwords(root, target_username, answers.password)
    return target_authorized_keys


def configure_raspberry_image(
    plan: ImagePlan, session: ImageSession, answers: SystemAnswers, tang: TangOptions
) -> None:
    _ensure_image_mounted(session)
    root = session.root_mount_path
    if plan.encrypt_system:
        get_backend(plan.distribution).refuse_finished(root)
    device_module.mark_changed(session.device)
    _seed_boot_uuid(session)

    target_authorized_keys = _configure_users_and_keys(session, answers)

    _configure_hostname(root, answers.hostname)

    populate_pacman_keys(plan.distribution, root)

    if answers.update:
        _update_system(plan, root)

    if plan.root_filesystem == "btrfs":
        install_packages(plan.distribution, root, "btrfs-progs")

    if plan.distribution == "retropie":
        _run_retropie_procedures(session, answers)

    if plan.encrypt_system:
        configure_encryption(plan, session, target_authorized_keys, tang)
