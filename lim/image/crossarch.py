import functools
import platform
import shutil
import struct
import tempfile
from pathlib import Path

from lim.core import fsutil, runner, ui
from lim.core.errors import LimError

_NATIVE_HOSTS = {
    None: ("aarch64", "armv7l", "armv6l", "arm64"),
    "aarch64": ("aarch64", "arm64"),
    "armv7": ("armv7l", "armv8l"),
    "armv6": ("armv6l", "armv7l", "armv8l"),
    "x86_64": ("x86_64",),
}
_HANDLERS = {
    "aarch64": "qemu-aarch64",
    "armv7": "qemu-arm",
    "armv6": "qemu-arm",
    "x86_64": "qemu-x86_64",
}
_AARCH32_ARCHITECTURES = ("armv7", "armv6")
_ELF_MACHINE_ARM = 40
_ELF_MACHINES = {62: "x86_64", 183: "aarch64"}
_ELF32_HEADER_SIZE = 52
_ELF_HEADER_SIZES = {b"\x7fELF\x01": _ELF32_HEADER_SIZE, b"\x7fELF\x02": 64}
_ELF32_PROGRAM_HEADER_SIZE = 32
_EF_ARM_EABI_VER5 = 0x05000000
_PT_LOAD = 1
_PF_READ_EXECUTE = 5
_PAGE_ALIGNMENT = 0x1000
_AARCH32_PROBE_BASE = 0x10000
_AARCH32_PROBE_EXIT_ZERO = (0xE3A00000, 0xE3A07001, 0xEF000000)
_ELF_PROBES = ("usr/bin/env", "bin/busybox")
_SHT_ARM_ATTRIBUTES = 0x70000003
_TAG_FILE = 1
_TAG_CPU_ARCH = 6
_STRING_TAGS = (4, 5)
_TAG_COMPATIBILITY = 32
# Exception: v6T2 (8) sits between v6KZ and v7 but needs Thumb-2, which the ARM1176 lacks.
_ARMV6_CPU_ARCHS = frozenset((0, 1, 2, 3, 4, 5, 6, 7, 9))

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


def _aarch32_probe() -> bytes:
    code = struct.pack("<3I", *_AARCH32_PROBE_EXIT_ZERO)
    code_offset = _ELF32_HEADER_SIZE + _ELF32_PROGRAM_HEADER_SIZE
    size = code_offset + len(code)
    header = struct.pack(
        "<4s5B7xHHIIIIIHHHHHH",
        b"\x7fELF",
        1,
        1,
        1,
        0,
        0,
        2,
        _ELF_MACHINE_ARM,
        1,
        _AARCH32_PROBE_BASE + code_offset,
        _ELF32_HEADER_SIZE,
        0,
        _EF_ARM_EABI_VER5,
        _ELF32_HEADER_SIZE,
        _ELF32_PROGRAM_HEADER_SIZE,
        1,
        0,
        0,
        0,
    )
    program = struct.pack(
        "<8I",
        _PT_LOAD,
        0,
        _AARCH32_PROBE_BASE,
        _AARCH32_PROBE_BASE,
        size,
        size,
        _PF_READ_EXECUTE,
        _PAGE_ALIGNMENT,
    )
    return header + program + code


@functools.cache
def aarch32_executes() -> bool:
    with tempfile.TemporaryDirectory() as directory:
        probe = Path(directory) / "aarch32-probe"
        probe.write_bytes(_aarch32_probe())
        probe.chmod(0o700)
        try:
            return runner.succeeds([str(probe)])
        except OSError:
            return False


def runs_natively(architecture: str | None) -> bool:
    machine = platform.machine()
    if architecture in _AARCH32_ARCHITECTURES and machine in _NATIVE_HOSTS["aarch64"]:
        return not qemu_binfmt_enabled(architecture) and aarch32_executes()
    return machine in _NATIVE_HOSTS[architecture]


def auto_enable(architecture: str | None) -> bool:
    command = next((cmd for tool, cmd in _BINFMT_INSTALLERS.items() if shutil.which(tool)), None)
    if command is None:
        ui.warning("lim knows no package manager of this machine (apt-get/dnf/zypper/pacman).")
        return False
    runner.run(command, sudo=True, check=False, input_text=ui.no_piped_answers())
    runner.run(["systemctl", "restart", "systemd-binfmt"], sudo=True, check=False)
    return qemu_binfmt_enabled(architecture)


def ensure_ready(architecture: str | None) -> None:
    if runs_natively(architecture):
        return
    if qemu_binfmt_enabled(architecture):
        ui.info("This machine runs the programs of the image through qemu.")
        return
    ui.warning(
        f"This machine ({platform.machine()}) cannot run the programs of the image yet, and lim "
        "has to run some of them."
    )
    if ui.confirm("Install qemu-user-static on this machine now?"):
        if auto_enable(architecture):
            ui.success("This machine can run the programs of the image now.")
            return
        ui.warning("The installation did not help.")
    raise LimError(
        "This machine cannot run the programs of the image. Install qemu-user-static with "
        "binfmt by hand, or run lim on the new device itself, started from USB.\n"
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


def _uleb128(data: bytes, offset: int) -> tuple[int, int]:
    value = shift = 0
    while data[offset] & 0x80:
        value |= (data[offset] & 0x7F) << shift
        shift += 7
        offset += 1
    return value | data[offset] << shift, offset + 1


def _cpu_arch_in_tags(data: bytes, offset: int, end: int) -> int | None:
    while offset < end:
        tag, offset = _uleb128(data, offset)
        if tag == _TAG_CPU_ARCH:
            return _uleb128(data, offset)[0]
        if tag == _TAG_COMPATIBILITY:
            offset = data.index(b"\0", _uleb128(data, offset)[1]) + 1
        elif tag in _STRING_TAGS or (tag > _TAG_COMPATIBILITY and tag % 2):
            offset = data.index(b"\0", offset) + 1
        else:
            offset = _uleb128(data, offset)[1]
    return None


def _cpu_arch_in_attributes(section: bytes, order: str) -> int | None:
    if section[:1] != b"A":
        return None
    offset = 1
    while offset < len(section):
        (length,) = struct.unpack_from(f"{order}I", section, offset)
        vendor_end = section.index(b"\0", offset + 4)
        scope = vendor_end + 1
        if section[offset + 4 : vendor_end] == b"aeabi" and section[scope] == _TAG_FILE:
            (size,) = struct.unpack_from(f"{order}I", section, scope + 1)
            end = scope + size
            if end > offset + length:
                return None
            return _cpu_arch_in_tags(section[:end], scope + 5, end)
        if length == 0:
            return None
        offset += length
    return None


def _arm_cpu_arch(data: bytes, order: str) -> int | None:
    if data[4] != 1:
        return None
    (section_offset,) = struct.unpack_from(f"{order}I", data, 32)
    entry_size, count = struct.unpack_from(f"{order}HH", data, 46)
    for index in range(count):
        kind, _, _, offset, size = struct.unpack_from(
            f"{order}5I", data, section_offset + index * entry_size + 4
        )
        if kind == _SHT_ARM_ATTRIBUTES:
            return _cpu_arch_in_attributes(data[offset : offset + size], order)
    return None


def _arm_architecture(data: bytes, order: str) -> str:
    try:
        cpu_arch = _arm_cpu_arch(data, order)
    except (IndexError, ValueError, struct.error):
        cpu_arch = None
    return "armv6" if cpu_arch in _ARMV6_CPU_ARCHS else "armv7"


def image_architecture(root: Path) -> str:
    probe = _elf_probe(root)
    data = probe.read_bytes()
    if data[:5] not in _ELF_HEADER_SIZES or len(data) < _ELF_HEADER_SIZES[data[:5]]:
        raise LimError(f"{probe} is no ELF binary; cannot tell the image architecture.")
    order = "<" if data[5] == 1 else ">"
    (machine,) = struct.unpack_from(f"{order}H", data, 18)
    if machine == _ELF_MACHINE_ARM:
        return _arm_architecture(data, order)
    if machine not in _ELF_MACHINES:
        raise LimError(f"{probe} targets ELF machine {machine}, which lim cannot chroot into.")
    return _ELF_MACHINES[machine]
