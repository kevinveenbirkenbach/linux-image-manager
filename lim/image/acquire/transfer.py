import shutil
import sys
from pathlib import Path

from lim.core import device as device_module
from lim.core import fsutil, runner, ui
from lim.core.errors import LimError
from lim.image.acquire import cache, loopimg
from lim.image.plan import DEFAULT_BOOT_SIZE, ImagePlan
from lim.image.session import ImageSession
from lim.storage.common import run_fdisk

MKFS_FORCE_FLAG_BY_FILESYSTEM = {
    "ext4": "-F",
    "btrfs": "-f",
}


def download_image(plan: ImagePlan, *, again: bool) -> None:
    if plan.image_path.is_file() and not again:
        ui.info(f"Using the image on this machine: {plan.image_path}")
        return
    cache.make_image_folder(plan)
    plan.image_path.unlink(missing_ok=True)
    ui.info(f"Downloading the image to {plan.image_path}...")
    quiet = [] if sys.stderr.isatty() else ["-nv"]
    try:
        runner.run(
            ["wget", *quiet, plan.download_url, "-O", str(plan.image_path)],
            error_msg=f"The download from {plan.download_url} failed. Is this machine online?",
        )
    except BaseException:
        plan.image_path.unlink(missing_ok=True)
        raise


def arch_partition_input(boot_size: str) -> str:
    return f"o\np\nn\np\n1\n\n{boot_size}\nt\nc\nn\np\n2\n\n\nw\n"


def decompress_command(image_path: Path) -> list[str]:
    suffix = image_path.suffix
    if suffix == ".zip":
        return ["unzip", "-p", str(image_path)]
    if suffix == ".gz":
        return ["gunzip", "-c", str(image_path)]
    if suffix == ".iso":
        return ["pv", str(image_path)]
    if suffix == ".xz":
        return ["unxz", "-c", str(image_path)]
    raise LimError(f"lim cannot unpack {image_path.name}; it reads .xz, .gz, .zip and .iso files.")


def _luks_format_root(plan: ImagePlan, session: ImageSession) -> None:
    if not session.luks_passphrase:
        raise LimError(f"No passphrase was given for {session.root_partition_path}.")
    luks_format = [
        "cryptsetup",
        "luksFormat",
        "-c",
        "aes-xts-plain64",
        "-s",
        "512",
        "-h",
        "sha512",
        "--use-random",
        "-i",
        "1000",
    ]
    if plan.luks_memory_cost:
        luks_format += ["--pbkdf-memory", plan.luks_memory_cost]
    ui.info(f"Encrypting {session.root_partition_path}...")
    runner.run(
        [*luks_format, session.root_partition_path],
        input_text=f"{session.luks_passphrase}\n",
        sudo=True,
    )


def format_root(plan: ImagePlan, session: ImageSession) -> None:
    force_flag = MKFS_FORCE_FLAG_BY_FILESYSTEM.get(plan.root_filesystem)
    if force_flag is None:
        raise LimError(f'Root filesystem "{plan.root_filesystem}" isn\'t supported.')
    runner.run([f"mkfs.{plan.root_filesystem}", force_flag, session.root_mapper_path], sudo=True)


def clear_signatures(session: ImageSession) -> None:
    device_module.start_writing(session.device, device_module.ERASED)
    runner.run(["wipefs", "-a", session.device.path], sudo=True)


def _create_partitions(plan: ImagePlan, session: ImageSession) -> None:
    boot_size = plan.boot_size or DEFAULT_BOOT_SIZE
    ui.info("Creating the partitions; fdisk prints questions, and lim answers them...")
    if session.drops_old_signatures:
        clear_signatures(session)
    device_module.start_writing(session.device, device_module.ERASED)
    run_fdisk(session.device.path, arch_partition_input(boot_size), [])
    runner.run(["mkfs.vfat", session.boot_partition_path], sudo=True)


def transfer_arch_image(plan: ImagePlan, session: ImageSession) -> None:
    _create_partitions(plan, session)

    if plan.encrypt_system:
        _luks_format_root(plan, session)
        session.decrypt_root()

    format_root(plan, session)
    session.mount_partitions()

    ui.info("Copying the root files to the disk...")
    runner.run(
        ["bsdtar", "-xpf", str(plan.image_path), "-C", str(session.root_mount_path)],
        sudo=True,
    )
    drop_stock_host_keys(session.root_mount_path)
    runner.sync_disks()

    ui.info("Copying the boot files to the disk...")
    boot_source = session.root_mount_path / "boot"
    fsutil.refuse_symlinks(session.root_mount_path, boot_source)
    for entry in sorted(boot_source.iterdir()):
        runner.run(["mv", str(entry), str(session.boot_mount_path)], sudo=True)
    _fix_boot_fstab(session)


def drop_stock_host_keys(root: Path) -> None:
    ssh_folder = root / "etc/ssh"
    fsutil.refuse_symlinks(root, ssh_folder)
    stock_keys = [str(key) for key in sorted(ssh_folder.glob("ssh_host_*"))]
    if stock_keys:
        ui.info("Removing the SSH host keys shipped in the image...")
        runner.run(["rm", "-f", "--", *stock_keys], sudo=True)


def _create_encrypted_layout(plan: ImagePlan, session: ImageSession) -> None:
    _create_partitions(plan, session)
    _luks_format_root(plan, session)
    session.decrypt_root()
    format_root(plan, session)
    session.mount_partitions()


def _copy_tree(source: str, target: str, flags: list[str]) -> None:
    if shutil.which("rsync"):
        runner.run(["rsync", *flags, "--info=progress2", f"{source}/", f"{target}/"], sudo=True)
    else:
        runner.run(["cp", "-a", f"{source}/.", target], sudo=True)


def _fix_boot_fstab(session: ImageSession) -> None:
    fstab = session.root_mount_path / "etc/fstab"
    fsutil.refuse_symlinks(session.root_mount_path, fstab)
    if not fstab.is_file():
        return
    lines = []
    for line in fstab.read_text().splitlines():
        fields = line.split()
        if not line.lstrip().startswith("#") and fields[1:2] and fields[1].startswith("/boot"):
            fields[0] = fsutil.by_uuid(session.boot_partition_uuid, session.boot_partition_path)
            lines.append("  ".join(fields))
        else:
            lines.append(line)
    fstab.write_text("".join(f"{entry}\n" for entry in lines))


def transfer_disk_image(plan: ImagePlan, session: ImageSession) -> None:
    raw = plan.image_path.with_suffix("")
    ui.info(f"Unpacking the image to {raw}...")
    runner.pipeline(
        decompress_command(plan.image_path),
        ["dd", f"of={raw}", "bs=4M", "conv=fsync", "status=progress"],
        error_msg=f"Unpacking {plan.image_path} failed. Is the drive of {raw.parent} full?",
    )
    loop = loopimg.attach(raw)
    source_boot = session.working_folder / "source-boot"
    source_root = session.working_folder / "source-root"
    try:
        source_boot.mkdir()
        source_root.mkdir()
        runner.wait_for_partitions()
        runner.run(["mount", "-o", "ro", loopimg.partition(loop, 1), str(source_boot)], sudo=True)
        runner.run(["mount", "-o", "ro", loopimg.partition(loop, 2), str(source_root)], sudo=True)

        _create_encrypted_layout(plan, session)

        ui.info("Copying the root files to the encrypted partition...")
        _copy_tree(str(source_root), str(session.root_mount_path), ["-aHAX"])
        drop_stock_host_keys(session.root_mount_path)
        ui.info("Copying the boot files...")
        _copy_tree(str(source_boot), str(session.boot_mount_path), ["-a"])
        runner.sync_disks()
        _fix_boot_fstab(session)
    finally:
        for path in (source_boot, source_root):
            if fsutil.may_be_mounted(path):
                runner.run(["umount", str(path)], sudo=True, check=False)
        loopimg.detach(loop)
        for path in (source_boot, source_root):
            runner.run(["rmdir", str(path)], sudo=True, check=False)


def transfer_image(plan: ImagePlan, session: ImageSession) -> None:
    if plan.distribution == "arch":
        transfer_arch_image(plan, session)
        return
    if plan.encrypt_system:
        transfer_disk_image(plan, session)
        return
    blocksize = session.device.optimal_blocksize
    ui.info(f"Writing the image to {session.device.path}...")
    device_module.start_writing(session.device, device_module.ERASED)
    runner.pipeline(
        decompress_command(plan.image_path),
        [
            "dd",
            f"of={session.device.path}",
            f"bs={blocksize}",
            "conv=fsync",
            "status=progress",
        ],
        sudo_last=True,
        error_msg=f"Writing {plan.image_path} to {session.device.path} failed.",
    )
    runner.sync_disks()
    runner.wait_for_partitions()
