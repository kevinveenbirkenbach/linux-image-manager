import re
from pathlib import Path

from lim.core import fsutil, luks, system, ui
from lim.image.acquire.transfer import MKFS_FORCE_FLAG_BY_FILESYSTEM
from lim.image.plan import ImagePlan
from lim.image.security import hostkeys, publickey
from lim.image.security.unlock import LONGEST_NAME, RECORD_NAME

FILE_SYSTEMS = tuple(MKFS_FORCE_FLAG_BY_FILESYSTEM)
LOGIN_NAME = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
SYSTEM_ACCOUNTS = frozenset(
    [
        "root",
        "daemon",
        "bin",
        "sys",
        "sync",
        "games",
        "man",
        "lp",
        "mail",
        "news",
        "uucp",
        "proxy",
        "www-data",
        "backup",
        "list",
        "irc",
        "_apt",
        "nobody",
    ]
)


def _why_no_key_is_usable(path: Path, text: str) -> str:
    if publickey.holds_one_without_the_spaces_in_from(text):
        return (
            f"The from in front of the key in {path} holds a space. The SSH server takes it for a "
            "part of the address, so write only a comma between two addresses. For an encrypted "
            "disk leave from out."
        )
    return (
        f"{path} holds no SSH public key that lim can use. ssh-keygen -t ed25519 makes one. "
        "With options in front of it, the SSH server has to take each value: from needs an "
        "whole address, one with * or a network, permitopen a host with the number of a port. "
        "For an encrypted disk leave from out."
    )


def _public_key_problem(path: Path) -> str | None:
    if not fsutil.names_a_file(path):
        return f"There is no file {path}."
    try:
        text = path.read_text()
    except OSError as exc:
        return f"lim cannot read {path}: {exc.strerror}."
    except UnicodeDecodeError:
        return f"{path} holds signs that are no UTF-8. Take them out; look at the comment first."
    if "PRIVATE KEY" in text:
        return f"{path} is the private key. lim needs the public one; its name ends in .pub."
    if not publickey.holds_one(text):
        return _why_no_key_is_usable(path, text)
    return hostkeys.path_problem(path)


def ask_public_key(prompt: str, *, required: bool) -> Path | None:
    while True:
        typed = ui.ask(prompt)
        if not typed and not required:
            return None
        path = system.user_path(typed)
        problem = _public_key_problem(path) if typed else "The SSH public key is needed."
        if problem is None:
            return path
        ui.ask_again(problem)


def ask_unlock_key(prompt: str) -> Path:
    while True:
        path = ask_public_key(prompt, required=True)
        if path is not None and publickey.unlocks_a_disk(path.read_text()):
            return path
        ui.ask_again(publickey.why_no_unlock(path))


def ask_hostname(prompt: str, *, required: bool) -> str:
    while True:
        hostname = ui.ask(prompt)
        if RECORD_NAME.fullmatch(hostname) or not (hostname or required):
            return hostname
        ui.ask_again(
            f"{hostname!r} is no valid hostname: take at most {LONGEST_NAME} letters, digits, - "
            "and dots, and start with a letter or a digit."
        )


def ask_login_user() -> str:
    while True:
        user = (
            ui.ask("Login name to create on the system (Enter for pi):")
            or "pi"  # nocheck: clean.default-value -- prompt advertises pi
        )
        if LOGIN_NAME.fullmatch(user) and user not in SYSTEM_ACCOUNTS:
            return user
        ui.ask_again(
            f"{user!r} cannot be used: take small letters, digits, - or _, start with a letter, "
            "and not root or another account of the system itself."
        )


def ask_login_password() -> str:
    return ui.ask_new_secret(
        "Password of the login user (for sudo; SSH login works only with your key):",
        "Repeat the password of the login user:",
        required=True,
    )


def ask_luks_passphrase() -> str:
    return luks.ask_new_passphrase("you need it at every start of the device")


def ask_download_again(plan: ImagePlan) -> bool:
    if plan.download_url is None or not plan.image_path.is_file():
        return False
    ui.info(f"The image is on this machine already: {plan.image_path}")
    again = ui.confirm("Should it be downloaded again?")
    if again:
        system.require_tools("wget")
    return again


def ask_file_system(plan: ImagePlan, *, written: bool) -> str:
    names = " or ".join(FILE_SYSTEMS)
    if not plan.formatted_by_lim:
        question = f"File system the image uses, {names} (Enter if you do not know):"
    elif written:
        question = f"File system for the new system, {names} (ext4 if you are not sure):"
    else:
        question = f"File system of the system on the disk, {names}:"
    while True:
        answer = ui.ask(question)
        if answer in FILE_SYSTEMS or not (answer or plan.formatted_by_lim):
            return answer
        ui.ask_again(f"lim supports {' and '.join(FILE_SYSTEMS)} here.")
