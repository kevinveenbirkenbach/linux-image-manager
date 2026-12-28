import signal

from lim.core import device as device_module
from lim.core import runner, system, ui
from lim.core.errors import LimError
from lim.image.session import ImageSession, in_chroot


def _stay_until_exit(shell: list[str]) -> None:
    try:
        runner.run(shell, sudo=True, check=False)
    except KeyboardInterrupt as stop:
        if stop.args != (signal.SIGINT,):
            raise


def run_chroot() -> None:
    ui.warning(
        "Programs of the system on the disk run as root on this machine. Choose only a disk you "
        "trust."
    )
    device = device_module.select_whole_disk()
    session = ImageSession(device)
    if not device_module.is_block_device(session.root_partition_path):
        raise LimError(
            f"{device.path} has no partition {session.root_partition_path}, so it holds no "
            "image that lim wrote."
        )
    encrypted = session.root_is_luks()
    if encrypted:
        system.require_tools("cryptsetup")
    try:
        session.make_working_folder()
        session.make_mount_folders()
        session.decrypt_root()
        session.mount_partitions()
        session.mount_chroot_binds()
        session.offer_qemu()
        session.copy_qemu()
        session.copy_resolv_conf()
        shell = in_chroot(session.root_mount_path, ["/bin/bash"])
        if not runner.succeeds([*shell, "-c", "exit"], sudo=True):
            raise LimError(f"The image on {device.path} has no /bin/bash that lim could start.")
        end = "locks" if encrypted else "unmounts"
        ui.success(f"You are inside the image now. Type exit to leave it; lim then {end} it again.")
        _stay_until_exit(shell)
    finally:
        session.destructor()
