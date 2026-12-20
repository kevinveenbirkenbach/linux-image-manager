from lim.core.errors import LimError
from lim.image.initramfs.update import remote, run, running
from lim.image.initramfs.update.options import BootUpdateMode, BootUpdateOptions
from lim.image.security.tang.options import TangOptions


def _refuse_offline_only(options: BootUpdateOptions, tang: TangOptions) -> None:
    if tang.binds() or tang.remove or options.accept_boot_files:
        raise LimError(
            "Tang unlock options and --accept-boot-file need the offline boot-update; "
            "drop --remote and --running-system."
        )


def boot_update(options: BootUpdateOptions, mode: BootUpdateMode, tang: TangOptions) -> None:
    if mode.running_system or mode.remote_requested():
        _refuse_offline_only(options, tang)
    if mode.running_system:
        running.run_running_system(options, mode)
    elif mode.remote_requested():
        remote.update_remote(options, mode)
    else:
        run.run_boot_update(options, tang)
