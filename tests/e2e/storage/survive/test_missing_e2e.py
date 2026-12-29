import re
from pathlib import Path

import pytest

from lim.core import luks
from lim.storage import tables
from tests.e2e.storage import _blockdev
from tests.e2e.storage._blockdev import ADD_KEY, OPEN, Step, passphrase_after, select

pytestmark = _blockdev.BOOT_STORAGE
GENERATORS = Path("/usr/lib/systemd/system-generators")


def _boot_units(tmp_path: Path) -> Path:
    units = tmp_path / "units"
    units.mkdir()
    for generator in ("systemd-fstab-generator", "systemd-cryptsetup-generator"):
        _blockdev.run([str(GENERATORS / generator), *[str(units)] * 3], stdin_text=None)
    return units


def _escaped(path: str) -> str:
    return _blockdev.run(["systemd-escape", "--path", path], stdin_text=None).stdout.strip()


def _assert_boot_goes_on_without(units: Path, folder: str, crypt_names: list[str]) -> None:
    mount = f"{_escaped(folder)}.mount"
    assert (units / "local-fs.target.wants" / mount).is_symlink()
    assert not (units / "local-fs.target.requires" / mount).exists()
    assert "local-fs.target" in re.findall(
        r"^Before=(\S+)$", (units / mount).read_text(), re.MULTILINE
    )
    required = [path.name for path in (units / "cryptsetup.target.requires").glob("*")]
    for name in crypt_names:
        escaped = _blockdev.run(["systemd-escape", name], stdin_text=None).stdout.strip()
        assert f"systemd-cryptsetup@{escaped}.service" not in required
    waits = [path.read_text() for path in units.glob("dev-*.device.d/*timeout.conf")]
    assert any("TimeoutSec=1min 30s" in wait or "TimeoutSec=90" in wait for wait in waits)


def test_a_missing_single_drive_does_not_stop_the_boot(lim, single, tmp_path):
    drive = single("drive")
    lim("single-boot", [select(drive), passphrase_after(ADD_KEY)])
    name = _blockdev.lasting_name(drive.partition_path)

    _assert_boot_goes_on_without(_boot_units(tmp_path), f"/media/{name}", [name])


def _btrfs_lines() -> list[list[str]]:
    return [row for row in _blockdev.table_rows(luks.FSTAB_PATH) if row[2] == "btrfs"]


def _register_pair(lim, pair: list[_blockdev.Drive]) -> str:
    before = _btrfs_lines()
    steps = [select(member) for member in pair]
    lim("raid1-boot", [*steps, *(passphrase_after(ADD_KEY) for _ in pair)])
    (line,) = [line for line in _btrfs_lines() if line not in before]
    return line[1]


def test_a_missing_raid1_disk_does_not_stop_the_boot(lim, pair, tmp_path):
    folder = _register_pair(lim, pair)
    names = [_blockdev.lasting_name(member.device.path) for member in pair]

    _assert_boot_goes_on_without(_boot_units(tmp_path), folder, names)


def _degraded_command(lim, left: _blockdev.Drive) -> list[str]:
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
    _blockdev.detach(pair[missing])
    _blockdev.run(["btrfs", "device", "scan", "--forget"], stdin_text=None)
    left = pair[1 - missing]

    command = _degraded_command(lim, left)
    assert command[-1] == folder
    _blockdev.run(command, stdin_text=None)
    assert (Path(folder) / _blockdev.PAYLOAD_NAME).read_text() == _blockdev.written_on("pair")
    (Path(folder) / "while-one-was-missing").write_bytes(b"new" * _blockdev.MIB)

    lim("umount", [select(left)])
    _blockdev.plug_in(pair[missing], backing)
    with pytest.raises(AssertionError, match="1 of 2 disks"):
        lim("mount", [select(left), passphrase_after(OPEN)])
    lim("mount", [select(pair[missing]), passphrase_after(OPEN)])
    assert (Path(folder) / _blockdev.PAYLOAD_NAME).read_text() == _blockdev.written_on("pair")

    scrub = ["btrfs", "scrub", "start", "-B", folder]
    _blockdev.run(scrub, stdin_text=None)
    again = _blockdev.run(scrub, stdin_text=None)
    assert "no errors found" in again.stdout
    soft = ["-dconvert=raid1,soft", "-mconvert=raid1,soft"]
    _blockdev.run(["btrfs", "balance", "start", *soft, folder], stdin_text=None)
    assert (Path(folder) / "while-one-was-missing").read_bytes() == b"new" * _blockdev.MIB


def _register_pair_like_an_older_lim(pair: list[_blockdev.Drive]) -> str:
    luks.LUKS_KEY_DIRECTORY.mkdir(mode=0o700, exist_ok=True)
    names = ["encrypteddrive-lim-e2e-a", "encrypteddrive-lim-e2e-b"]
    for name, member in zip(names, pair, strict=True):
        key = luks.LUKS_KEY_DIRECTORY / f"{name}.keyfile"
        key.write_bytes(name.encode() * 100)
        _blockdev.run(
            ["cryptsetup", "luksAddKey", *_blockdev.LUKS_FLAGS, member.device.path, str(key)],
            stdin_text=f"{_blockdev.THROWAWAY_LUKS_PHRASE}\n",
        )
        uuid = _blockdev.blkid(member.device.path, "UUID")
        with luks.CRYPTTAB_PATH.open("a") as crypttab:
            crypttab.write(f"{name} UUID={uuid} {key} luks\n")
    folder = str(_blockdev.MEDIA / names[0])
    with luks.FSTAB_PATH.open("a") as fstab:
        fstab.write(f"/dev/mapper/{names[0]} {folder} btrfs   defaults   0       2\n")
    return folder


def _back_up(lim, left: _blockdev.Drive, image_stem: Path) -> None:
    steps = [Step("Name of the new image file", image_stem), Step("Press Enter to start", "")]
    lim("backup", [select(left), *steps])
    opens = ["cryptsetup", "open", "--test-passphrase", f"{image_stem}.img"]
    _blockdev.run(opens, stdin_text=f"{_blockdev.THROWAWAY_LUKS_PHRASE}\n")


def _missing_number(folder: str) -> str:
    shown = _blockdev.run(["btrfs", "filesystem", "show", folder], stdin_text=None).stdout
    lines = [line.split() for line in shown.splitlines() if "devid" in line]
    (lost,) = {"1", "2"} - {line[1] for line in lines if "MISSING" not in line}
    return lost


def _forget(uuid: str) -> None:
    lines = luks.CRYPTTAB_PATH.read_text().splitlines(keepends=True)
    (lost,) = [line for line in lines if f"UUID={uuid}" in line]
    luks.CRYPTTAB_PATH.write_text("".join(line for line in lines if line != lost))
    Path(lost.split()[2]).unlink()


@pytest.mark.parametrize("registered_by", ["this lim", "an older lim"])
def test_a_replaced_raid1_disk_keeps_the_mount_folder(lim, pair, drives, tmp_path, registered_by):
    older = registered_by == "an older lim"
    folder = _register_pair_like_an_older_lim(pair) if older else _register_pair(lim, pair)
    others = [line for line in _btrfs_lines() if line[1] != folder]
    lost_uuid = _blockdev.blkid(pair[0].device.path, "UUID")
    _blockdev.detach(pair[0])
    _blockdev.run(["btrfs", "device", "scan", "--forget"], stdin_text=None)
    _back_up(lim, pair[1], tmp_path / "last-copy")

    command = _degraded_command(lim, pair[1])
    _blockdev.run(command, stdin_text=None)
    assert (Path(command[-1]) / _blockdev.PAYLOAD_NAME).read_text() == _blockdev.written_on("pair")
    spare = drives(_blockdev.sparse(tmp_path / "spare.img", 320), partscan=False)
    _blockdev.luks_format(spare.device.path)
    _blockdev.luks_open(spare.device.path, "lim-e2e-spare")
    new, lost = _blockdev.mapper_path("lim-e2e-spare"), _missing_number(command[-1])
    replace = ["btrfs", "replace", "start", "-B", lost, new, command[-1]]
    _blockdev.run(replace, stdin_text=None)
    soft = ["-dconvert=raid1,soft", "-mconvert=raid1,soft"]
    _blockdev.run(["btrfs", "balance", "start", *soft, command[-1]], stdin_text=None)
    is_the_lost_one = [Step("Is it the lost disk of this RAID1", "y")] * older
    steps = [select(pair[1]), select(spare), passphrase_after(ADD_KEY), *is_the_lost_one]
    lim("raid1-boot", steps)

    findmnt = ["findmnt", "-no", "UUID", command[-1]]
    source = f"UUID={_blockdev.run(findmnt, stdin_text=None).stdout.strip()}"
    options = f"defaults,{tables.SURVIVES_FSTAB}"
    assert _btrfs_lines() == [*others, [source, folder, "btrfs", options, "0", "2"]]
    assert (Path(command[-1]) / _blockdev.PAYLOAD_NAME).read_text() == _blockdev.written_on("pair")
    _forget(lost_uuid)
    lim("umount", [select(spare)])
    for number, member in enumerate((pair[1], spare)):
        steps = [select(member), passphrase_after(OPEN)]
        if number:
            lim("mount", steps)
        else:
            with pytest.raises(AssertionError, match="1 of 2 disks"):
                lim("mount", steps)
    assert (Path(folder) / _blockdev.PAYLOAD_NAME).read_text() == _blockdev.written_on("pair")
