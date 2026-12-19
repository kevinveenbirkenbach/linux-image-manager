from lim.image.initramfs.update import remote, run, running
from lim.image.initramfs.update.options import BootUpdateMode, BootUpdateOptions


def boot_update(options: BootUpdateOptions, mode: BootUpdateMode) -> None:
    if mode.running_system:
        running.run_running_system(options, mode)
    elif mode.remote_requested():
        remote.update_remote(options, mode)
    else:
        run.run_boot_update(options)
