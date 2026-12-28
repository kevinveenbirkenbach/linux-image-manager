import gzip
import hashlib
import os
import shutil
import struct
import subprocess
from pathlib import Path

from tests.e2e.image.source import _artifacts

RASPIOS = _artifacts.FIXTURES / "raspios"
KERNELS = {
    "6.18.65+rpt-rpi-v8": ("kernel8.img", "initramfs8"),
    "6.18.65+rpt-rpi-2712": ("kernel_2712.img", "initramfs_2712"),
}
KERNEL_WITH_INITRAMFS = "6.18.65+rpt-rpi-v8"
DM_CRYPT = "kernel/drivers/md/dm-crypt.ko.xz"
FIRST_USER_ID = 1000
BUILD_LOG = "var/log/stand-in-initramfs.log"
FAILING_HOOK = "etc/initramfs-tools/hooks/zz-failing"
STOCK_KEY = "stock host key of the image\n"
STOCK_KEYS = tuple(f"etc/ssh/ssh_host_{kind}_key" for kind in ("ecdsa", "ed25519", "rsa"))
REGENERATE_UNIT = "regenerate_ssh_host_keys.service"
MACHINE = "usr/lib/stand-in/busybox"
USR_MERGED = ("bin", "lib", "sbin")
FOLDERS = (
    "boot/firmware",
    "dev",
    "etc/systemd/system/sysinit.target.wants",
    "home/pi",
    "proc",
    "root",
    "run",
    "sys",
    "tmp",
    "usr/lib/stand-in",
    "usr/sbin",
    "var/lib/apt/lists",
    "var/lib/dpkg/info",
    "var/lib/dpkg/triggers",
    "var/log/journal",
    "var/tmp",
)
APPLETS = (
    *("awk", "base64", "cat", "chmod", "chown", "cp", "cpio", "cut", "date", "find", "grep"),
    *("gzip", "head", "hostname", "id", "ln", "ls", "mkdir", "mktemp", "mv", "passwd", "readlink"),
    *("rm", "rmdir", "run-parts", "sed", "seq", "sh", "sha256sum", "sleep", "sort", "stat"),
    *("tail", "touch", "tr"),
)
PARTITIONS = {"BOOTDEV": f"{_artifacts.DISK_ID}-01", "ROOTDEV": f"{_artifacts.DISK_ID}-02"}
CAPABILITY, PING = "security.capability", "usr/bin/ping"
CAP_NET_RAW = 13
PING_CAPABILITY = struct.pack("<5I", 0x02000001, 1 << CAP_NET_RAW, 0, 0, 0)
ACL, JOURNAL = "system.posix_acl_access", "var/log/journal"
ADM_GROUP, UNNAMED = 4, 0xFFFFFFFF
JOURNAL_ACL = struct.pack("<I", 2) + b"".join(
    struct.pack("<HHI", *entry)
    for entry in (
        (0x01, 7, UNNAMED),
        (0x04, 5, UNNAMED),
        (0x08, 5, ADM_GROUP),
        (0x10, 5, UNNAMED),
        (0x20, 5, UNNAMED),
    )
)
HARD_LINKS = ("usr/bin/perl", "usr/bin/perl5.40.1")


def _overlay(source: Path, tree: Path) -> None:
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        if path.is_dir() or relative.parts[0] == "DEBIAN":
            continue
        target = tree / (relative.with_suffix("") if path.suffix == ".sh" else relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(path.read_bytes())
        target.chmod(0o755 if os.access(path, os.X_OK) else 0o644)


def _register(package: Path, info: Path) -> None:
    control = package / "DEBIAN/control"
    (info / f"{package.name}.control").write_bytes(control.read_bytes())
    conffiles = package / "DEBIAN/conffiles"
    if conffiles.is_file():
        sums = (
            f"{hashlib.sha256((package / name.lstrip('/')).read_bytes()).hexdigest()}  {name}\n"
            for name in conffiles.read_text().split()
        )
        (info / f"{package.name}.conffiles").write_text("".join(sums))


def _install_packages(tree: Path, busybox: Path) -> None:
    for package in sorted((RASPIOS / "installed").iterdir()):
        _overlay(package, tree)
        _register(package, tree / "var/lib/dpkg/info")
    archive = tree / "var/lib/stand-in/archive"
    shutil.copytree(RASPIOS / "archive", archive)
    for program in sorted(archive.rglob("*.sh")):
        program.rename(program.with_suffix(""))
    shutil.copyfile(busybox, tree / MACHINE)
    (tree / MACHINE).chmod(0o755)
    (tree / "usr/bin/env").hardlink_to(tree / MACHINE)
    (archive / "busybox/usr/bin").mkdir(parents=True)
    (archive / "busybox/usr/bin/busybox").hardlink_to(tree / MACHINE)
    for applet in APPLETS:
        (tree / "usr/bin" / applet).symlink_to(f"/{MACHINE}")


def _stock_initramfs(busybox: Path, workdir: Path) -> bytes:
    (workdir / "init").write_text("stock initramfs of the image\n")
    packed = subprocess.run(
        [str(busybox), "cpio", "-o", "-H", "newc"],
        input=b"init\n",
        cwd=workdir,
        capture_output=True,
        check=True,
    )
    return gzip.compress(packed.stdout)


def _add_kernels(tree: Path, initramfs: bytes) -> None:
    for kernel in KERNELS:
        (tree / f"boot/vmlinuz-{kernel}").write_text(f"kernel {kernel}\n")
        module = tree / "usr/lib/modules" / kernel / DM_CRYPT
        module.parent.mkdir(parents=True)
        module.write_text(f"dm-crypt of {kernel}\n")
        (tree / "usr/lib/modules" / kernel / "modules.builtin").touch()
    (tree / f"boot/initrd.img-{KERNEL_WITH_INITRAMFS}").write_bytes(initramfs)


def _add_stock_keys(tree: Path) -> None:
    for key in STOCK_KEYS:
        (tree / key).write_text(STOCK_KEY)
        (tree / key).chmod(0o600)
        (tree / f"{key}.pub").write_text(STOCK_KEY)


def _add_special_files(tree: Path) -> None:
    (tree / PING).write_text("ping\n")
    os.setxattr(tree / PING, CAPABILITY, PING_CAPABILITY)
    os.setxattr(tree / JOURNAL, ACL, JOURNAL_ACL)
    first, second = (tree / name for name in HARD_LINKS)
    first.write_text("perl\n")
    second.hardlink_to(first)


def _name_partitions(path: Path) -> None:
    text = path.read_text()
    for name, partition in PARTITIONS.items():
        text = text.replace(name, partition)
    path.write_text(text)


def root_tree(tree: Path, initramfs: bytes) -> Path:
    for name in FOLDERS:
        (tree / name).mkdir(parents=True, exist_ok=True)
    for name in USR_MERGED:
        (tree / "usr" / name).mkdir(exist_ok=True)
        (tree / name).symlink_to(f"usr/{name}")
    _install_packages(tree, _artifacts.static_busybox())
    _overlay(RASPIOS / "system", tree)
    _name_partitions(tree / "etc/fstab")
    (tree / "etc/shadow").chmod(0o640)
    for name in ("tmp", "var/tmp"):
        (tree / name).chmod(0o1777)
    (tree / "etc/systemd/system/sysinit.target.wants" / REGENERATE_UNIT).symlink_to(
        f"/usr/lib/systemd/system/{REGENERATE_UNIT}"
    )
    (tree / "home/pi/.profile").write_text("umask 022\n")
    for path in (tree / "home/pi", tree / "home/pi/.profile"):
        os.chown(path, FIRST_USER_ID, FIRST_USER_ID)
    _add_kernels(tree, initramfs)
    _add_stock_keys(tree)
    _add_special_files(tree)
    return tree


def add_failing_hook(tree: Path, mode: int) -> None:
    hook = tree / FAILING_HOOK
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_bytes((RASPIOS / "failing-hook.sh").read_bytes())
    hook.chmod(mode)


def _boot_tree(tree: Path, initramfs: bytes, unset: tuple[str, ...]) -> Path:
    _overlay(RASPIOS / "boot", tree)
    config = (tree / "config.txt").read_text().splitlines(keepends=True)
    kept = [line for line in config if line.strip() not in unset]
    assert len(config) - len(kept) == len(unset)
    (tree / "config.txt").write_text("".join(kept))
    _name_partitions(tree / "cmdline.txt")
    for kernel, (image, _) in KERNELS.items():
        (tree / image).write_text(f"kernel {kernel}\n")
    (tree / KERNELS[KERNEL_WITH_INITRAMFS][1]).write_bytes(initramfs)
    (tree / "start4.elf").write_text("firmware\n")
    (tree / "overlays").mkdir()
    (tree / "overlays/dwc2.dtbo").write_text("overlay\n")
    return tree


def image_xz(path: Path, workdir: Path, unset: tuple[str, ...]) -> Path:
    initramfs = _stock_initramfs(_artifacts.static_busybox(), workdir)
    root = root_tree(workdir / "root-tree", initramfs)
    boot = _boot_tree(workdir / "boot-tree", initramfs, unset)
    return _artifacts.disk_xz(path, workdir, boot, root)
