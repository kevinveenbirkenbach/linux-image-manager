import contextlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from lim.image.initramfs import mkinitcpio_hooks
from tests.e2e.image import _answers, _blockdev


@dataclass(frozen=True)
class Disk:
    boot_uuid: str
    luks_uuid: str
    boot: Path
    root: Path

    def table(self, name: str) -> list[list[str]]:
        lines = (self.root / "etc" / name).read_text().splitlines()
        return [line.split() for line in lines if line.strip() and not line.startswith("#")]

    def mount_sources(self) -> dict[str, str]:
        return {fields[1]: fields[0] for fields in self.table("fstab")}

    def mapping_sources(self) -> dict[str, str]:
        return {fields[0]: fields[1] for fields in self.table("crypttab")}

    def hooks(self) -> list[str]:
        _, (path, array) = mkinitcpio_hooks.effective_hooks(self.root)
        return mkinitcpio_hooks.hook_names(array, path)

    def kernel_arguments(self) -> list[str]:
        script = self.boot / "boot.scr"
        if not script.is_file():
            return (self.boot / "cmdline.txt").read_text().split()
        lines = script.read_bytes().decode(errors="replace").splitlines()
        return next(line for line in lines if line.startswith("setenv bootargs")).split()


@contextlib.contextmanager
def _opened(device: str, workdir: Path, options: str) -> Iterator[Disk]:
    luks = f"{device}p2"
    mapper_name = f"lim-e2e-check-{device.removeprefix('/dev/')}"
    with (
        _blockdev.mounted_with(options, f"{device}p1", workdir / "finished-boot") as boot,
        _blockdev.unlocked(luks, _answers.LUKS_PHRASE, mapper_name) as mapper,
        _blockdev.mounted_with(options, mapper, workdir / "finished-root") as root,
    ):
        yield Disk(_blockdev.uuid(f"{device}p1"), _blockdev.uuid(luks), boot, root)


def opened(device: str, workdir: Path) -> contextlib.AbstractContextManager[Disk]:
    return _opened(device, workdir, "ro")


def opened_for_writing(device: str, workdir: Path) -> contextlib.AbstractContextManager[Disk]:
    return _opened(device, workdir, "rw")


def assert_found_by_uuid(disk: Disk) -> None:
    mapper_name = f"linux-image-manager-{disk.luks_uuid}"
    assert disk.mount_sources() == {
        "/boot": f"UUID={disk.boot_uuid}",
        "/": f"/dev/mapper/{mapper_name}",
    }
    assert disk.mapping_sources() == {mapper_name: f"UUID={disk.luks_uuid}"}
    assert {
        f"cryptdevice=UUID={disk.luks_uuid}:{mapper_name}",
        f"root=/dev/mapper/{mapper_name}",
    } <= set(disk.kernel_arguments())
