import pwd
from dataclasses import dataclass, field
from pathlib import Path

from lim.core import device as device_module
from lim.core import fsutil, profiles, ui, write_plan
from lim.core.errors import LimError
from lim.image import crossarch
from lim.image.acquire import cache, choosers, questions, tools, transfer, verify
from lim.image.initramfs import can_encrypt, get_backend
from lim.image.plan import ImagePlan
from lim.image.security import accounts, hostkeys, unlock
from lim.image.security.encryption import configure_encryption
from lim.image.security.tang.options import NO_TANG
from lim.image.session import ImageSession, chroot_run, chroot_script
from lim.packages import (
    PACMAN_DISTRIBUTIONS,
    install_packages,
    populate_pacman_keys,
    update_pacman_system,
)

PUBLIC_KEY_PROMPT = "Path to your SSH public key, such as ~/.ssh/id_ed25519.pub:"
SUDOERS_DROP_IN = "/etc/sudoers.d/lim-login-user"


@dataclass
class _Answers:
    host_user: str
    device: device_module.PluggedDisk
    pubkey: Path
    hostname: str
    login_user: str
    login_password: str = field(repr=False)
    luks_passphrase: str = field(repr=False)
    replace_record: bool


def _intro() -> None:
    ui.info(
        "lim asks its questions first. Then it writes the image, encrypts it and sets up the "
        "unlocking over Tor without asking again. Have these two ready:"
    )
    ui.say("  - the SD card, USB stick or SSD of the Raspberry Pi, plugged into this machine")
    ui.say("    (for a built-in SSD: start the Pi from USB and run lim on it)")
    ui.say("  - your SSH public key; ssh-keygen -t ed25519 makes one if you have none")
    ui.warning("The disk you choose is erased completely. lim shows it to you before.")


def _select_target() -> device_module.PluggedDisk:
    return write_plan.confirm_plan(device_module.select_whole_disk(), write_plan.ERASES_DEVICE)


def _ask_hostname(host_user: str, *, auto_confirm: bool) -> tuple[str, bool]:
    records = unlock.records_dir(Path(pwd.getpwnam(host_user).pw_dir))
    while True:
        hostname = questions.ask_hostname(
            "Hostname for the system, its name in your network:", required=True
        )
        saved = unlock.saved_as(records, unlock.record_name(hostname))
        if saved is None:
            return hostname, False
        if saved != hostname:
            twin = (
                f"{hostname!r} differs only in case from {saved!r}, which has an unlock record, "
                "and ssh would trust the host keys of both. Choose another hostname, or type "
                f"{saved} to re-flash that device."
            )
            if auto_confirm:
                raise LimError(twin)
            ui.ask_again(twin)
            continue
        existing = records / f"{saved}.json"
        if auto_confirm:
            raise LimError(
                f"An unlock record for {hostname!r} already exists at {existing}. Run without "
                "--auto-confirm to confirm replacing it (re-flash of that device), or choose "
                "another hostname."
            )
        ui.warning(f"An unlock record for {hostname!r} already exists at {existing}.")
        if ui.confirm(
            "Is this the same device? With y, lim replaces its record and pinned host key; with n, "
            "you choose another hostname."
        ):
            return hostname, True
        ui.ask_again("Choose another hostname.")


def _collect(
    plan: ImagePlan, source: profiles.ImageSource | None, *, auto_confirm: bool
) -> _Answers | None:
    _intro()
    if not ui.confirm("Continue?"):
        return None
    if source is None:
        choosers.choose_linux_image(plan)
    else:
        choosers.preselect(plan, source)
    verify.confirm_unverified(plan)
    if not can_encrypt(plan):
        raise LimError(
            f"guided writes only encrypted systems, and lim cannot encrypt {plan.distribution}. "
            "Start again and choose another one, such as raspios."
        )
    plan.root_filesystem = (
        plan.root_filesystem or "ext4"  # nocheck: clean.default-value -- wizard formats ext4
    )
    crossarch.ensure_ready(plan.architecture)
    host_user = cache.prepare_image_folder(plan)
    tools.require_for_the_new_system(plan)
    device = _select_target()
    hostname, replace_record = _ask_hostname(host_user, auto_confirm=auto_confirm)
    login_user = questions.ask_login_user()
    login_password = questions.ask_login_password()
    pubkey = questions.ask_unlock_key(PUBLIC_KEY_PROMPT)
    luks_passphrase = questions.ask_luks_passphrase()
    ui.last_question()
    return _Answers(
        host_user,
        device,
        pubkey,
        hostname,
        login_user,
        login_password,
        luks_passphrase,
        replace_record=replace_record,
    )


def _build_authorized_keys(session: ImageSession, pubkey: Path) -> Path:
    authorized_keys = session.working_folder / "authorized_keys"
    authorized_keys.write_text(pubkey.read_text())
    return authorized_keys


def _apply_system_config(session: ImageSession, hostname: str) -> str:
    root = session.root_mount_path
    fsutil.refuse_symlinks(root, root / "etc/hostname")
    if hostname:
        (root / "etc/hostname").write_text(hostname + "\n")
    (session.boot_mount_path / "ssh").write_text("")
    return (root / "etc/hostname").read_text().strip()


def _configure_login_user(session: ImageSession, user: str, password: str, pubkey: Path) -> None:
    ui.info(f"Creating the login user {user}...")
    root = session.root_mount_path
    chroot_script(root, "login-user.sh", user, pubkey.read_text().strip(), SUDOERS_DROP_IN)
    accounts.let_ssh_take_only_keys(root)
    chroot_run(
        root,
        ["chpasswd"],
        input_text=f"{user}:{password}\n",
        error_msg=f"Failed to set the password of {user}.",
    )


def _save_unlock_record(
    plan: ImagePlan, answers: _Answers, session: ImageSession, hostname: str, onion: str | None
) -> bool:
    if not onion:
        return False
    entry = pwd.getpwnam(answers.host_user)
    backend = get_backend(plan.distribution)
    record = {
        "target": onion,
        "key": str(answers.pubkey).removesuffix(".pub"),
        "unlock_command": backend.unlock_command(),
        "hostname": hostname,
        "luks_uuid": session.root_partition_uuid,
    }
    root = session.root_mount_path
    keys = unlock.PinKeys(backend.host_public_keys(root), _system_keys(root))
    return unlock.save_and_pin(entry, record, keys, answers.pubkey, replace=answers.replace_record)


def _system_keys(root: Path) -> list[str]:
    try:
        return hostkeys.system_public_keys(root)
    except (OSError, LimError) as exc:
        ui.warning(f"Could not read the running system's sshd host key: {exc}")
        return []


def _print_summary(
    answers: _Answers, hostname: str, onion: str | None, command: str, *, recorded: bool
) -> None:
    ui.info(f"Disk          : {answers.device.path}  (hostname: {hostname})")
    if onion:
        ui.info(f"Onion address : {onion}")
    if recorded:
        alias = hostkeys.host_key_alias(unlock.record_name(hostname))
        way = f"torsocks ssh -t {alias} {command}" if command else f"torsocks ssh {alias}"
        ui.info(f"Unlock later  : lim --type remote-unlock   (or: {way})")
    ui.info(f"Then log in   : ssh {answers.login_user}@<address of the Raspberry Pi>")
    ui.info("To use a bigger disk instead, clone this one onto it and grow the copy:")
    ui.say("  parted <disk> resizepart 2 100%")
    ui.say("  cryptsetup resize <mapper> && resize2fs <mapper>")


def _execute(plan: ImagePlan, answers: _Answers) -> None:
    transfer.download_image(plan, again=False)
    verify.verify_image(plan)
    session = ImageSession(answers.device)
    session.luks_passphrase = answers.luks_passphrase
    session.drops_old_signatures = True
    authorized_keys = None
    try:
        session.make_working_folder()
        session.make_mount_folders()
        transfer.transfer_image(plan, session)
        authorized_keys = _build_authorized_keys(session, answers.pubkey)
        hostname = _apply_system_config(session, answers.hostname)
        session.mount_chroot_binds()
        session.copy_resolv_conf()
        populate_pacman_keys(plan.distribution, session.root_mount_path)
        if plan.distribution in PACMAN_DISTRIBUTIONS:
            update_pacman_system(session.root_mount_path)
        onion = configure_encryption(plan, session, authorized_keys, NO_TANG)
        install_packages(plan.distribution, session.root_mount_path, "sudo")
        _configure_login_user(session, answers.login_user, answers.login_password, answers.pubkey)
        recorded = _save_unlock_record(plan, answers, session, hostname, onion)
        command = get_backend(plan.distribution).unlock_command()
        _print_summary(answers, hostname, onion, command, recorded=recorded)
    finally:
        if authorized_keys is not None:
            authorized_keys.unlink(missing_ok=True)
        session.destructor()
    ui.success("Encrypted Linux image is ready.")
    ui.info(write_plan.HOW_IT_STARTS)


def guided_profile(name: str) -> profiles.Profile:
    profile = profiles.load(name)
    if profile.command != "guided":
        raise LimError(
            f"Profile {name} uses lim --type {profile.command}, not guided; run that command."
        )
    return profile


def run_guided(profile_name: str | None, *, auto_confirm: bool) -> None:
    plan = ImagePlan(encrypt_system=True, tor_unlock=True)
    source = None if profile_name is None else guided_profile(profile_name).source
    answers = _collect(plan, source, auto_confirm=auto_confirm)
    if answers is None:
        ui.info("Stopped. Nothing was written to a disk.")
        return
    _execute(plan, answers)
