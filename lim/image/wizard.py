import pwd
from dataclasses import dataclass
from pathlib import Path

from lim.core import device as device_module
from lim.core import fsutil, profiles, ui, write_plan
from lim.core.errors import LimError
from lim.image import crossarch
from lim.image.acquire import cache, choosers, transfer, verify
from lim.image.initramfs import can_encrypt, get_backend
from lim.image.plan import ImagePlan
from lim.image.security import hostkeys, unlock
from lim.image.security.encryption import configure_encryption
from lim.image.security.tang.options import NO_TANG
from lim.image.session import ImageSession, chroot_run, chroot_script
from lim.packages import install_packages, populate_pacman_keys

SUDOERS_DROP_IN = "/etc/sudoers.d/lim-login-user"


@dataclass
class _Answers:
    host_user: str
    device: device_module.PluggedDisk
    pubkey: Path
    hostname: str
    login_user: str
    login_password: str
    replace_record: bool


def _intro() -> None:
    ui.info("Guided encrypted Linux image setup with Tor remote unlock.")
    ui.info("The TARGET must be an attached block device:")
    ui.info("  - internal SSD: boot the Pi from USB, then target /dev/sda or /dev/nvme0n1")
    ui.info("  - golden image: target a spare USB stick, clone it onto the SSD afterwards")
    ui.warning("The target device will be COMPLETELY ERASED.")


def _select_target() -> device_module.PluggedDisk:
    return write_plan.confirm_plan(device_module.select_device(), write_plan.ERASES_DEVICE)


def _ask_pubkey() -> Path:
    answer = ui.ask("Path to the SSH PUBLIC key (unlocks AND logs in):").strip()
    if not answer:
        raise LimError("No SSH public key path given.")
    pubkey = Path(answer).expanduser()
    if not pubkey.is_file():
        raise LimError(f"SSH public key {pubkey} not found.")
    return pubkey


def _ask_login_password(user: str) -> str:
    password = ui.ask_secret(f"Password for {user} (used for sudo; SSH login stays key-only):")
    if not password:
        raise LimError(
            "A login password is required: sudo needs it, and it replaces the image's "
            "stock password."
        )
    if ui.ask_secret(f"Repeat the password for {user}:") != password:
        raise LimError("Passwords didn't match.")
    return password


def _ask_hostname(host_user: str, *, auto_confirm: bool) -> tuple[str, bool]:
    records = unlock.records_dir(Path(pwd.getpwnam(host_user).pw_dir))
    while True:
        hostname = ui.ask("Hostname for the system:").strip()
        if not hostname:
            ui.warning("A hostname is required: its unlock record is checked before the write.")
            continue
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
            ui.warning(twin)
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
            "Re-flash that device and replace its record and pinned host key after the write? "
            "Answer N to choose another hostname."
        ):
            return hostname, True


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
            f"The guided wizard cannot set up an encrypted boot for {plan.distribution}."
        )
    plan.root_filesystem = (
        plan.root_filesystem or "ext4"  # nocheck: clean.default-value -- wizard formats ext4
    )
    device = _select_target()
    host_user = cache.prepare_image_folder(plan)
    hostname, replace_record = _ask_hostname(host_user, auto_confirm=auto_confirm)
    login_user = (
        ui.ask("Login username to create on the system (default pi):").strip()
        or "pi"  # nocheck: clean.default-value -- prompt advertises pi
    )
    login_password = _ask_login_password(login_user)
    pubkey = _ask_pubkey()
    crossarch.ensure_ready(plan.architecture)
    ui.success("All questions answered: the build now runs unattended.")
    return _Answers(
        host_user,
        device,
        pubkey,
        hostname,
        login_user,
        login_password,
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
    ui.info(f"Configuring login user {user}...")
    root = session.root_mount_path
    chroot_script(root, "login-user.sh", user, pubkey.read_text().strip(), SUDOERS_DROP_IN)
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


def _print_summary(answers: _Answers, hostname: str, onion: str | None, *, recorded: bool) -> None:
    ui.success("Encrypted Linux image is ready.")
    ui.info(f"Target device : {answers.device.path}  (hostname: {hostname})")
    if onion:
        ui.info(f"Onion address : {onion}")
    if recorded:
        alias = hostkeys.host_key_alias(unlock.record_name(hostname))
        ui.info(f"Unlock later  : lim --type remote-unlock   (or: torsocks ssh {alias})")
    ui.info(f"After unlock, log in: ssh {answers.login_user}@<the box>")
    ui.info("Golden image? Clone this device onto the SSD, then grow it:")
    ui.info("  parted <ssd> resizepart 2 100% && cryptsetup resize <mapper> && resize2fs <mapper>")


def _execute(plan: ImagePlan, answers: _Answers) -> None:
    transfer.download_image(plan, force_prompt=False)
    verify.verify_image(plan)
    session = ImageSession(answers.device)
    authorized_keys = None
    try:
        session.make_working_folder()
        session.make_mount_folders()
        transfer.transfer_image(plan, session, interactive=False)
        authorized_keys = _build_authorized_keys(session, answers.pubkey)
        hostname = _apply_system_config(session, answers.hostname)
        session.mount_chroot_binds()
        session.copy_resolv_conf()
        populate_pacman_keys(plan.distribution, session.root_mount_path)
        onion = configure_encryption(plan, session, authorized_keys, NO_TANG)
        install_packages(plan.distribution, session.root_mount_path, "sudo")
        _configure_login_user(session, answers.login_user, answers.login_password, answers.pubkey)
        recorded = _save_unlock_record(plan, answers, session, hostname, onion)
        _print_summary(answers, hostname, onion, recorded=recorded)
    finally:
        if authorized_keys is not None:
            authorized_keys.unlink(missing_ok=True)
        session.destructor()


def guided_profile(name: str) -> profiles.Profile:
    profile = profiles.load(name)
    if profile.command != "guided":
        raise LimError(
            f"Profile {name} uses lim --type {profile.command}, not guided; run that command."
        )
    return profile


def run_guided(profile_name: str | None, *, auto_confirm: bool) -> None:
    ui.header()
    plan = ImagePlan(encrypt_system=True, tor_unlock=True)
    source = None if profile_name is None else guided_profile(profile_name).source
    answers = _collect(plan, source, auto_confirm=auto_confirm)
    if answers is None:
        ui.info("Aborted.")
        return
    _execute(plan, answers)
