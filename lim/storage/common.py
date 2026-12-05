import tempfile
from dataclasses import dataclass
from pathlib import Path

from lim.core import device as device_module
from lim.core import runner, system, ui
from lim.core.device import Device


@dataclass(frozen=True)
class StorageTarget:
    device: Device

    @property
    def mapper_name(self) -> str:
        return f"encrypteddrive-{self.device.name}"

    @property
    def mapper_path(self) -> str:
        return f"/dev/mapper/{self.mapper_name}"

    @property
    def mount_path(self) -> str:
        return f"/media/{self.mapper_name}"

    @property
    def partition_path(self) -> str:
        return self.device.partition(1)


def select_storage_target() -> StorageTarget:
    target = StorageTarget(device_module.select_device())
    ui.info(f"mapper name set to : {target.mapper_name}")
    ui.info(f"mapper path set to : {target.mapper_path}")
    ui.info(f"mount path set to : {target.mount_path}")
    return target


def _restrict_volume_root(target: StorageTarget) -> None:
    user = system.real_user()
    staging = Path(tempfile.mkdtemp(prefix="lim-mount-"))
    volume = staging / "volume"
    volume.mkdir()
    ui.info("Own partition by user...")
    try:
        runner.run(["mount", target.mapper_path, str(volume)], sudo=True)
        try:
            runner.run(["chown", f"{user}:{user}", str(volume)], sudo=True)
            runner.run(["chmod", "0700", str(volume)], sudo=True)
        finally:
            runner.run(["umount", str(volume)], sudo=True)
    finally:
        volume.rmdir()
        staging.rmdir()


def mount_private(target: StorageTarget) -> None:
    _restrict_volume_root(target)
    ui.info(f'Creating mount folder under "{target.mount_path}"...')
    runner.run(["mkdir", "-p", target.mount_path], sudo=True)
    ui.info("Mount partition...")
    runner.run(["mount", target.mapper_path, target.mount_path], sudo=True)
