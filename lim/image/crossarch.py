import platform
import shutil
from pathlib import Path

from lim.core import fsutil, runner, ui
from lim.core.errors import LimError

_NATIVE_HOSTS = {
    None: ("aarch64", "armv7l", "armv6l", "arm64"),
    "aarch64": ("aarch64", "arm64"),
    "armv7": ("aarch64", "arm64", "armv7l"),
    "x86_64": ("x86_64",),
}
_HANDLERS = {"aarch64": "qemu-aarch64", "armv7": "qemu-arm", "x86_64": "qemu-x86_64"}
_ELF_MACHINES = {40: "armv7", 62: "x86_64", 183: "aarch64"}
_ELF_PROBES = ("usr/bin/env", "bin/busybox")

_BINFMT_INSTALLERS = {
    "apt-get": ["apt-get", "install", "-y", "qemu-user-static", "binfmt-support"],
    "dnf": ["dnf", "install", "-y", "qemu-user-static"],
    "zypper": ["zypper", "--non-interactive", "install", "qemu-linux-user"],
    "pacman": ["pacman", "-S", "--needed", "--noconfirm", "qemu-user-static-binfmt"],
}


def _entry_enabled(entry: Path) -> bool:
    try:
        return entry.read_text().splitlines()[:1] == ["enabled"]
    except OSError:
        return False


def qemu_binfmt_enabled(architecture: str | None) -> bool:
    binfmt = Path("/proc/sys/fs/binfmt_misc")
    if architecture in _HANDLERS:
        return _entry_enabled(binfmt / _HANDLERS[architecture])
    return binfmt.is_dir() and any(_entry_enabled(e) for e in binfmt.glob("qemu-*"))


def runs_natively(architecture: str | None) -> bool:
    return platform.machine() in _NATIVE_HOSTS[architecture]


def auto_enable(architecture: str | None) -> bool:
    command = next((cmd for tool, cmd in _BINFMT_INSTALLERS.items() if shutil.which(tool)), None)
    if command is None:
        ui.warning("No supported host package manager found (apt-get/dnf/zypper/pacman).")
        return False
    runner.run(command, sudo=True, check=False)
    runner.run(["systemctl", "restart", "systemd-binfmt"], sudo=True, check=False)
    return qemu_binfmt_enabled(architecture)


def ensure_ready(architecture: str | None) -> None:
    if runs_natively(architecture):
        return
    if qemu_binfmt_enabled(architecture):
        ui.info("Cross-architecture build: qemu binfmt handlers are registered.")
        return
    ui.warning(
        f"Cross-architecture build: this host ({platform.machine()}) cannot run the "
        "image's ARM binaries in chroot yet."
    )
    if ui.confirm("Install qemu-user-static and register binfmt now?"):
        if auto_enable(architecture):
            ui.success("qemu binfmt handlers registered.")
            return
        ui.warning("Automatic setup did not register a handler.")
    raise LimError(
        "Cross-architecture chroot is not available. Install qemu-user-static + binfmt "
        "manually, or build on the target itself (e.g. the Pi booted from USB).\n"
        "  Arch/Manjaro : qemu-user-static + qemu-user-static-binfmt (AUR), "
        "then: sudo systemctl restart systemd-binfmt\n"
        "  Debian/Ubuntu: sudo apt install qemu-user-static binfmt-support"
    )


def _elf_probe(root: Path) -> Path:
    for relative in _ELF_PROBES:
        probe = root / relative
        try:
            fsutil.refuse_symlinks(root, probe)
        except LimError:
            continue
        if probe.is_file():
            return probe
    raise LimError(f"None of {', '.join(_ELF_PROBES)} is a plain file in {root}.")


def image_architecture(root: Path) -> str:
    probe = _elf_probe(root)
    with probe.open("rb") as handle:
        header = handle.read(20)
    if header[:4] != b"\x7fELF":
        raise LimError(f"{probe} is no ELF binary; cannot tell the image architecture.")
    machine = int.from_bytes(header[18:20], "little" if header[5] == 1 else "big")
    if machine not in _ELF_MACHINES:
        raise LimError(f"{probe} targets ELF machine {machine}, which lim cannot chroot into.")
    return _ELF_MACHINES[machine]
