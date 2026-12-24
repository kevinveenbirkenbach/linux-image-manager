import re
from pathlib import Path

import pytest

from lim.core import luks
from tests.e2e.storage import blockdev
from tests.e2e.storage.blockdev import passphrase_after, select

pytestmark = [*blockdev.ROOT_STORAGE, pytest.mark.usefixtures("boot_registry")]

ADD_KEY = "Running: cryptsetup luksAddKey"
OPEN = "Running: cryptsetup luksOpen"
GENERATORS = Path("/usr/lib/systemd/system-generators")


def _boot_units(tmp_path: Path) -> Path:
    units = tmp_path / "units"
    units.mkdir()
    for generator in ("systemd-fstab-generator", "systemd-cryptsetup-generator"):
        blockdev.run([str(GENERATORS / generator), *[str(units)] * 3], stdin_text=None)
    return units


def _escaped(path: str) -> str:
    return blockdev.run(["systemd-escape", "--path", path], stdin_text=None).stdout.strip()


def _assert_boot_goes_on_without(units: Path, folder: str, crypt_names: list[str]) -> None:
    mount = f"{_escaped(folder)}.mount"
    assert (units / "local-fs.target.wants" / mount).is_symlink()
    assert not (units / "local-fs.target.requires" / mount).exists()
    assert "local-fs.target" in re.findall(
        r"^Before=(\S+)$", (units / mount).read_text(), re.MULTILINE
    )
    required = [path.name for path in (units / "cryptsetup.target.requires").glob("*")]
    for name in crypt_names:
        escaped = blockdev.run(["systemd-escape", name], stdin_text=None).stdout.strip()
        assert f"systemd-cryptsetup@{escaped}.service" not in required
    waits = [path.read_text() for path in units.glob("dev-*.device.d/*timeout.conf")]
    assert any("TimeoutSec=1min 30s" in wait or "TimeoutSec=90" in wait for wait in waits)


def test_a_missing_single_drive_does_not_stop_the_boot(lim, single, tmp_path):
    drive = single("drive")
    lim("single-boot", [select(drive), passphrase_after(ADD_KEY)])
    name = blockdev.lasting_name(drive.partition_path)

    _assert_boot_goes_on_without(_boot_units(tmp_path), f"/media/{name}", [name])


def _register_pair(lim, pair: list[blockdev.Drive]) -> str:
    steps = [select(member) for member in pair]
    lim("raid1-boot", [*steps, *(passphrase_after(ADD_KEY) for _ in pair)])
    rows = blockdev.table_rows(luks.FSTAB_PATH)
    return next(row[1] for row in rows if "/media/encrypteddrive-" in row[1])


def test_a_missing_raid1_disk_does_not_stop_the_boot(lim, pair, tmp_path):
    folder = _register_pair(lim, pair)
    names = [blockdev.lasting_name(member.device.path) for member in pair]

    _assert_boot_goes_on_without(_boot_units(tmp_path), folder, names)


def _degraded_command(lim, left: blockdev.Drive) -> list[str]:
    with pytest.raises(AssertionError) as refused:
        lim("mount", [select(left), passphrase_after(OPEN)])
    lines = [line for line in str(refused.value).splitlines() if "of this RAID1" in line]
    assert len(lines) == 1
    return re.search(r'run "(mount -o degraded[^"]+)"', lines[0]).group(1).split()


@pytest.mark.parametrize("missing", [0, 1], ids=["first", "second"])
def test_the_command_lim_names_reaches_the_data_of_a_raid1_with_one_disk(
    lim, pair, tmp_path, missing
):
    folder = _register_pair(lim, pair)
    backing = tmp_path / ("first.img", "second.img")[missing]
    blockdev.detach(pair[missing])
    blockdev.run(["btrfs", "device", "scan", "--forget"], stdin_text=None)
    left = pair[1 - missing]

    command = _degraded_command(lim, left)
    assert command[-1] == folder
    blockdev.run(command, stdin_text=None)
    assert (Path(folder) / blockdev.PAYLOAD_NAME).read_text() == "mirrored\n"
    (Path(folder) / "while-one-was-missing").write_bytes(b"new" * blockdev.MIB)

    lim("umount", [select(left)])
    blockdev.plug_in(pair[missing], backing)
    with pytest.raises(AssertionError, match="1 of 2 disks"):
        lim("mount", [select(left), passphrase_after(OPEN)])
    lim("mount", [select(pair[missing]), passphrase_after(OPEN)])
    assert (Path(folder) / blockdev.PAYLOAD_NAME).read_text() == "mirrored\n"

    blockdev.run(["btrfs", "scrub", "start", "-B", folder], stdin_text=None)
    soft = ["-dconvert=raid1,soft", "-mconvert=raid1,soft"]
    blockdev.run(["btrfs", "balance", "start", *soft, folder], stdin_text=None)
    again = blockdev.run(["btrfs", "scrub", "start", "-B", folder], stdin_text=None)
    assert "no errors found" in again.stdout
    assert (Path(folder) / "while-one-was-missing").read_bytes() == b"new" * blockdev.MIB


def test_a_replaced_raid1_disk_keeps_the_mount_folder(lim, pair, drives, tmp_path):
    folder = _register_pair(lim, pair)
    blockdev.detach(pair[0])
    blockdev.run(["btrfs", "device", "scan", "--forget"], stdin_text=None)
    spare = drives(blockdev.sparse(tmp_path / "spare.img", 320), partscan=False)
    blockdev.luks_format(spare.device.path)
    blockdev.luks_open(spare.device.path, "lim-e2e-spare")

    blockdev.run(_degraded_command(lim, pair[1]), stdin_text=None)
    spare_mapper = blockdev.mapper_path("lim-e2e-spare")
    blockdev.run(["btrfs", "replace", "start", "-B", "1", spare_mapper, folder], stdin_text=None)
    lim("raid1-boot", [select(pair[1]), select(spare), passphrase_after(ADD_KEY)])

    folders = [row[1] for row in blockdev.table_rows(luks.FSTAB_PATH) if row[2] == "btrfs"]
    assert folders == [folder]
    assert (Path(folder) / blockdev.PAYLOAD_NAME).read_text() == "mirrored\n"
    lim("umount", [select(spare)])
    for number, member in enumerate((pair[1], spare)):
        steps = [select(member), passphrase_after(OPEN)]
        if number:
            lim("mount", steps)
        else:
            with pytest.raises(AssertionError, match="1 of 2 disks"):
                lim("mount", steps)
    assert (Path(folder) / blockdev.PAYLOAD_NAME).read_text() == "mirrored\n"
