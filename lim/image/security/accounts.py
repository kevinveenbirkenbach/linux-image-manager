import os
from pathlib import Path

from lim.core import fsutil, runner, ui
from lim.core.errors import LimError
from lim.image.session import chroot_run, chroot_script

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
    ui.info(f"Copying {source} to {authorized_keys}...")
    fsutil.refuse_symlinks(root, authorized_keys)
    target_ssh_folder.mkdir(parents=True, exist_ok=True)
    authorized_keys.write_text(source.read_text())
    target_ssh_folder.chmod(0o700)
    authorized_keys.chmod(0o600)


def select_target_user(root: Path, *, rename: bool) -> tuple[str, str]:
    target_home_path = root / "home"
    fsutil.refuse_symlinks(root, target_home_path)
    home_entries = sorted(path.name for path in target_home_path.iterdir())
    if not home_entries:
        raise LimError(f"No home directory found under {target_home_path}.")
    if len(home_entries) > 1:
        raise LimError(
            f"The system has several login users ({', '.join(home_entries)}), and lim cannot tell "
            "which one you mean. No user was changed."
        )
    [default_username] = home_entries
    if not rename or default_username == ADMINISTRATOR_USERNAME:
        return default_username, default_username
    fsutil.refuse_symlinks(root, target_home_path / default_username)
    fsutil.refuse_symlinks(root, target_home_path / ADMINISTRATOR_USERNAME)
    ui.info(f"Renaming the login user {default_username} to {ADMINISTRATOR_USERNAME}...")
    runner.run(
        [
            "mv",
            "-v",
            str(target_home_path / default_username),
            str(target_home_path / ADMINISTRATOR_USERNAME),
        ],
        sudo=True,
        error_msg=f"Renaming the home folder of {default_username} failed.",
    )
    return default_username, ADMINISTRATOR_USERNAME


def let_ssh_take_only_keys(root: Path) -> None:
    if not os.path.lexists(root / "etc/ssh/sshd_config"):
        ui.warning("The system has no settings of an SSH server, so lim switched no password off.")
        return
    chroot_script(
        root, "ssh-key-only.sh", error_msg="Switching off the SSH login by password failed."
    )
    ui.info("The SSH server of the device asks for your key from now on, not for a password.")


def change_passwords(root: Path, target_username: str, password: str) -> None:
    if not password:
        ui.warning(
            "The passwords of the system stay as they are. If they came with the image, everybody "
            "can look them up."
        )
        return
    ui.info(f"Setting the password of root and {target_username}...")
    chroot_run(
        root,
        ["chpasswd"],
        input_text="".join(f"{user}:{password}\n" for user in (target_username, "root")),
        error_msg="Setting the passwords failed.",
    )
