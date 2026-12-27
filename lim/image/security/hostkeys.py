import contextlib
import os
import pwd
import re
import shutil
from collections.abc import Iterator
from pathlib import Path

from lim.core import fsutil, runner, statefile
from lim.image.session import chroot_run

KNOWN_HOSTS_SUBPATH = ".config/lim/known_hosts"
SSH_CONFIG_SUBPATH = ".ssh/config"
LOCK_SUBPATH = ".config/lim/trust.lock"
RSA_HOST_KEY = "etc/ssh/ssh_host_rsa_key"
SYSTEM_HOST_KEY_GLOB = "etc/ssh/ssh_host_*_key.pub"


def host_key_alias(name: str) -> str:
    return f"boot.{name}"


def system_host_key_alias(name: str) -> str:
    return f"system.{name}"


def generate_system_keys(root: Path) -> None:
    rsa_key = root / RSA_HOST_KEY
    for path in (rsa_key, rsa_key.with_name(f"{rsa_key.name}.pub")):
        fsutil.refuse_symlinks(root, path)
    if shutil.which("ssh-keygen") is not None and not rsa_key.exists():
        runner.run(["ssh-keygen", "-q", "-t", "rsa", "-N", "", "-f", str(rsa_key)], sudo=True)
    chroot_run(root, ["ssh-keygen", "-A"])


def system_public_keys(root: Path) -> list[str]:
    fsutil.refuse_symlinks(root, root / "etc/ssh")
    paths = sorted(root.glob(SYSTEM_HOST_KEY_GLOB))
    for path in paths:
        fsutil.refuse_symlinks(root, path)
    return [path.read_text().strip() for path in paths if path.is_file()]


def known_hosts_path(home: Path) -> Path:
    return home / KNOWN_HOSTS_SUBPATH


def _pinned(known_hosts: Path, aliases: set[str]) -> list[str]:
    if not known_hosts.is_file():
        return []
    lines = known_hosts.read_text().splitlines()
    return [line for line in lines if line.split(" ", 1)[0] in aliases]


def is_pinned(known_hosts: Path, alias: str) -> bool:
    return bool(_pinned(known_hosts, {alias}))


def pins(known_hosts: Path, name: str) -> list[str]:
    return _pinned(known_hosts, _aliases(name))


def path_problem(path: Path) -> str | None:
    if "${" not in str(path):
        return None
    return f"ssh cannot use {path}: it reads ${{ in a path as a variable. Rename or move it."


def quoted(path: str | Path) -> str:
    text = str(path).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return f'"{text}"'


def pinned_options(alias: str, known_hosts: Path) -> list[str]:
    settings = (
        "StrictHostKeyChecking=yes",
        f"HostKeyAlias={alias}",
        f"UserKnownHostsFile={quoted(known_hosts)}",
        "GlobalKnownHostsFile=/dev/null",
        "KnownHostsCommand=none",
        "VerifyHostKeyDNS=no",
        "UpdateHostKeys=no",
        "ControlPath=none",
    )
    return [word for setting in settings for word in ("-o", setting)]


def replace_known_hosts(text: str, alias: str, public_keys: list[str]) -> str:
    kept = [line for line in text.splitlines() if line.split(" ", 1)[0] != alias]
    pinned = [f"{alias} {' '.join(key.split()[:2])}" for key in public_keys]
    return "\n".join([*kept, *pinned]) + "\n"


def replace_config_block(text: str, alias: str, block: str) -> str:
    begin, end = f"# lim:{alias}:begin", f"# lim:{alias}:end"
    pattern = rf"^{re.escape(begin)}\n.*?^{re.escape(end)}\n?"
    kept = re.sub(pattern, "", text, flags=re.MULTILINE | re.DOTALL)
    if kept and not kept.endswith("\n"):
        kept += "\n"
    return f"{kept}{begin}\n{block}{end}\n"


def config_block(alias: str, target: str, identity_file: str, known_hosts: Path) -> str:
    lines = [
        f"Host {alias}",
        f"  HostName {target}",
        "  User root",
        f"  HostKeyAlias {alias}",
        f"  UserKnownHostsFile {quoted(known_hosts)}",
        "  GlobalKnownHostsFile /dev/null",
        "  StrictHostKeyChecking yes",
    ]
    if identity_file:
        lines.append(f"  IdentityFile {quoted(identity_file)}")
    return "\n".join(lines) + "\n"


@contextlib.contextmanager
def trust_lock(owner: pwd.struct_passwd) -> Iterator[None]:
    with (
        statefile.as_owner(owner.pw_name, owner.pw_uid, owner.pw_gid),
        statefile.exclusive(Path(owner.pw_dir) / LOCK_SUBPATH, owner.pw_uid, owner.pw_gid),
    ):
        yield


def _write_owned(path: Path, text: str, owner: pwd.struct_passwd) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    statefile.write_atomic(path, text)
    for entry in (path, path.parent):
        os.chown(entry, owner.pw_uid, owner.pw_gid)


def pin_known_hosts(owner: pwd.struct_passwd, alias: str, public_keys: list[str]) -> None:
    known_hosts = known_hosts_path(Path(owner.pw_dir))
    with trust_lock(owner):
        current = known_hosts.read_text() if known_hosts.is_file() else ""
        _write_owned(known_hosts, replace_known_hosts(current, alias, public_keys), owner)


def _aliases(name: str) -> set[str]:
    return {host_key_alias(name), system_host_key_alias(name)}


def forget(owner: pwd.struct_passwd, name: str, saved: set[str]) -> None:
    known_hosts = known_hosts_path(Path(owner.pw_dir))
    same = {alias.casefold() for alias in _aliases(name)}
    recorded = {alias for other in saved for alias in _aliases(other)}
    with trust_lock(owner):
        if known_hosts.is_file():
            lines = known_hosts.read_text().splitlines(keepends=True)
            pins = [(line.split(" ", 1)[0], line) for line in lines]
            kept = [pin for alias, pin in pins if alias in recorded or alias.casefold() not in same]
            _write_owned(known_hosts, "".join(kept), owner)


def pin(
    owner: pwd.struct_passwd, name: str, target: str, identity_file: str, public_keys: list[str]
) -> str:
    home = Path(owner.pw_dir)
    alias = host_key_alias(name)
    known_hosts = known_hosts_path(home)
    ssh_config = home / SSH_CONFIG_SUBPATH
    block = config_block(alias, target, identity_file, known_hosts)
    with trust_lock(owner):
        pin_known_hosts(owner, alias, public_keys)
        current = ssh_config.read_text() if ssh_config.is_file() else ""
        _write_owned(ssh_config, replace_config_block(current, alias, block), owner)
    return alias
