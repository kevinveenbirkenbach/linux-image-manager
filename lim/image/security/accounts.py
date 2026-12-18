from pathlib import Path

from lim.core import fsutil, runner, ui
from lim.core.errors import LimError
from lim.image.session import chroot_run

ADMINISTRATOR_USERNAME = "administrator"


def configure_sudoers(root_mount_path: Path, username: str) -> None:
    sudo_config_dir = root_mount_path / "etc/sudoers.d"
    sudo_config_file = sudo_config_dir / username
    fsutil.refuse_symlinks(root_mount_path, sudo_config_file)
    sudo_config_dir.mkdir(parents=True, exist_ok=True)
    try:
        sudo_config_file.write_text(f"{username} ALL=(ALL:ALL) ALL\n")
        sudo_config_file.chmod(0o440)
    except OSError as exc:
        raise LimError(f"Failed to create sudoers file for {username}: {exc}") from exc


def configure_ssh_key(
    public_key_path: str, root: Path, target_ssh_folder: Path, authorized_keys: Path
) -> None:
    source = Path(public_key_path)
    if not source.is_file():
        raise LimError(
            f'The ssh key "{public_key_path}" can\'t be copied to '
            f'"{authorized_keys}" because it doesn\'t exist.'
        )
    ui.info("Copy ssh key to target...")
    fsutil.refuse_symlinks(root, authorized_keys)
    target_ssh_folder.mkdir(parents=True, exist_ok=True)
    authorized_keys.write_text(source.read_text())
    ui.info(f"{authorized_keys} contains the following: {authorized_keys.read_text()}")
    ui.info("Set permissions with chmod...")
    target_ssh_folder.chmod(0o700)
    authorized_keys.chmod(0o600)


def select_target_user(root: Path) -> tuple[str, str]:
    target_home_path = root / "home"
    fsutil.refuse_symlinks(root, target_home_path)
    home_entries = sorted(path.name for path in target_home_path.iterdir())
    if not home_entries:
        raise LimError(f"No home directory found under {target_home_path}.")
    default_username = home_entries[0]
    rename = default_username != ADMINISTRATOR_USERNAME and ui.confirm(
        f"Should the {default_username} be renamed to {ADMINISTRATOR_USERNAME}? "
    )
    if not rename:
        return default_username, default_username
    fsutil.refuse_symlinks(root, target_home_path / default_username)
    fsutil.refuse_symlinks(root, target_home_path / ADMINISTRATOR_USERNAME)
    ui.info(
        f"Rename home directory from {target_home_path / default_username} "
        f"to {target_home_path / ADMINISTRATOR_USERNAME}..."
    )
    runner.run(
        [
            "mv",
            "-v",
            str(target_home_path / default_username),
            str(target_home_path / ADMINISTRATOR_USERNAME),
        ],
        sudo=True,
        error_msg="Failed to rename home directory",
    )
    return default_username, ADMINISTRATOR_USERNAME


def change_passwords(root: Path, target_username: str) -> None:
    password = ui.ask_secret(
        f"Type in new password for user root and {target_username} (leave empty to skip): "
    )
    if not password:
        ui.info("No password change requested, skipped password change...")
        return
    repeated = ui.ask_secret(f'Repeat new password for "{target_username}": ')
    if password != repeated:
        raise LimError("Passwords didn't match.")
    ui.info("Changing passwords on target system...")
    chroot_run(
        root,
        ["chpasswd"],
        input_text="".join(f"{user}:{password}\n" for user in (target_username, "root")),
        error_msg="Failed to change password.",
    )
