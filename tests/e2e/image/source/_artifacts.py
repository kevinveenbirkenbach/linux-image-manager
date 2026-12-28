import io
import lzma
import os
import shutil
import struct
import subprocess
import tarfile
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
ROOTFS = FIXTURES / "rootfs"
STAND_INS = FIXTURES / "tools"
TOOL_LOG = "var/log/lim-e2e-tools.log"
STOCK_HOST_KEY = "etc/ssh/ssh_host_ed25519_key"
EMPTY_DIRS = (
    "bin",
    "dev",
    "etc/dropbear",
    "etc/ssh",
    "home/alarm",
    "proc",
    "root",
    "sys",
    "tmp",
    "usr/bin",
    "var/log",
)
APPLETS = ("cat", "chmod", "grep", "id", "mkdir", "mktemp", "rm", "sed", "seq", "sleep", "tr")
BUSYBOX_LINKS = {
    "bin/sh": "busybox",
    "bin/bash": "../usr/bin/bash",
    "bin/chown": "busybox",
    "usr/bin/env": "../../bin/busybox",
    **{f"usr/bin/{name}": "../../bin/busybox" for name in APPLETS},
}
SECTOR = 512
BOOT_START, BOOT_SECTORS = 2048, 32768
ROOT_START, ROOT_SECTORS = 34816, 65536
DISK_ID = "6c696d02"
PARTITION_SCRIPT = (
    f"label: dos\nlabel-id: 0x{DISK_ID}\nstart={BOOT_START}, size={BOOT_SECTORS}, type=c\n"
    f"start={ROOT_START}, size={ROOT_SECTORS}, type=83\n"
)
ELF_MAGIC = b"\x7fELF"
ELF64_LITTLE = (2, 1)
PT_INTERP = 3


def is_static_elf(path: Path) -> bool:
    data = path.read_bytes()
    if data[:4] != ELF_MAGIC or (data[4], data[5]) != ELF64_LITTLE:
        return False
    (phoff,) = struct.unpack_from("<Q", data, 0x20)
    phentsize, phnum = struct.unpack_from("<HH", data, 0x36)
    return all(
        struct.unpack_from("<I", data, phoff + index * phentsize)[0] != PT_INTERP
        for index in range(phnum)
    )


def static_busybox() -> Path | None:
    found = shutil.which("busybox")
    if found is None or not is_static_elf(Path(found)):
        return None
    return Path(found)


def _member(name: str, kind: bytes, mode: int) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.type, info.mode = kind, mode
    return info


def _add_bytes(archive: tarfile.TarFile, name: str, content: bytes, mode: int) -> None:
    info = _member(name, tarfile.REGTYPE, mode)
    info.size = len(content)
    archive.addfile(info, io.BytesIO(content))


def stand_ins() -> list[Path]:
    return sorted(STAND_INS.rglob("*.sh"))


def rootfs_tarball(path: Path, busybox: Path, tools: list[Path]) -> Path:
    with tarfile.open(path, "w:gz") as archive:
        for name in EMPTY_DIRS:
            archive.addfile(_member(name, tarfile.DIRTYPE, 0o755))
        for source in sorted(ROOTFS.rglob("*")):
            name = str(source.relative_to(ROOTFS))
            if source.is_dir():
                archive.addfile(_member(name, tarfile.DIRTYPE, 0o755))
            else:
                _add_bytes(archive, name, source.read_bytes(), 0o644)
        _add_bytes(archive, "bin/busybox", busybox.read_bytes(), 0o755)
        for link, target in BUSYBOX_LINKS.items():
            symlink = _member(link, tarfile.SYMTYPE, 0o777)
            symlink.linkname = target
            archive.addfile(symlink)
        for tool in tools:
            _add_bytes(archive, f"usr/bin/{tool.stem}", tool.read_bytes(), 0o755)
        _add_bytes(archive, STOCK_HOST_KEY, b"stock host key of the image\n", 0o600)
    return path


def _ext4(path: Path, tree: Path, sectors: int) -> bytes:
    subprocess.run(
        ["mkfs.ext4", "-q", "-F", "-d", str(tree), str(path), f"{sectors * SECTOR // 1024}k"],
        capture_output=True,
        check=True,
    )
    return path.read_bytes()


def _vfat(path: Path, tree: Path, sectors: int) -> bytes:
    subprocess.run(
        ["mkfs.vfat", "-C", str(path), str(sectors * SECTOR // 1024)],
        capture_output=True,
        check=True,
    )
    subprocess.run(
        ["mcopy", "-s", "-i", str(path), *map(str, sorted(tree.iterdir())), "::/"],
        capture_output=True,
        check=True,
        env={**os.environ, "MTOOLS_SKIP_CHECK": "1"},
    )
    return path.read_bytes()


def disk_xz(path: Path, workdir: Path, boot_tree: Path, root_tree: Path) -> Path:
    partitions = (
        (BOOT_START, _vfat(workdir / "boot.fs", boot_tree, BOOT_SECTORS)),
        (ROOT_START, _ext4(workdir / "root.fs", root_tree, ROOT_SECTORS)),
    )
    disk = workdir / "disk.img"
    with disk.open("wb") as handle:
        handle.truncate((ROOT_START + ROOT_SECTORS) * SECTOR)
    subprocess.run(["sfdisk", "--quiet", str(disk)], input=PARTITION_SCRIPT, text=True, check=True)
    with disk.open("r+b") as handle:
        for start, filesystem in partitions:
            handle.seek(start * SECTOR)
            handle.write(filesystem)
    with disk.open("rb") as source, lzma.open(path, "wb", preset=0) as target:
        shutil.copyfileobj(source, target)
    disk.unlink()
    return path


def disk_image_xz(path: Path, workdir: Path) -> Path:
    root_tree = workdir / "root-tree"
    shutil.copytree(ROOTFS, root_tree, ignore=shutil.ignore_patterns("boot"))
    (root_tree / "boot").mkdir()
    (root_tree / STOCK_HOST_KEY).parent.mkdir(parents=True)
    (root_tree / STOCK_HOST_KEY).write_bytes(b"stock host key of the image\n")
    return disk_xz(path, workdir, ROOTFS / "boot", root_tree)
