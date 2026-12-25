from pathlib import Path

import pytest

from lim.core import luks
from lim.storage import tables
from tests.e2e.storage import blockdev
from tests.e2e.storage.blockdev import ADD_KEY, OPEN, passphrase_after, select

pytestmark = blockdev.BOOT_STORAGE


def _keyfile(drive: blockdev.Drive) -> Path:
    source = f"UUID={blockdev.blkid(drive.partition_path, 'UUID')}"
    rows = blockdev.table_rows(luks.CRYPTTAB_PATH)
    return next(Path(row[2]) for row in rows if row[1] == source)


def _register(lim, drive: blockdev.Drive) -> None:
    lim("single-boot", [select(drive), passphrase_after(ADD_KEY)])


def test_drives_that_swap_their_device_names_keep_keys_folders_and_data(lim, single, tmp_path):
    one, two = single("one"), single("two")
    for drive in (one, two):
        _register(lim, drive)
    names = [blockdev.lasting_name(drive.partition_path) for drive in (one, two)]
    for drive in (one, two):
        blockdev.detach(drive)
    blockdev.plug_in(one, tmp_path / "two.img")
    blockdev.plug_in(two, tmp_path / "one.img")

    for drive, name, wrote in ((one, names[1], "two"), (two, names[0], "one")):
        assert blockdev.unlocks_with_keyfile(drive.partition_path, _keyfile(drive))
        lim("mount", [select(drive), passphrase_after(OPEN)])
        payload = blockdev.MEDIA / name / blockdev.PAYLOAD_NAME
        assert payload.read_text() == f"written on {wrote}\n"
        lim("umount", [select(drive)])


def test_a_second_drive_under_the_same_device_name_leaves_the_first_key_alone(lim, single):
    first = single("first")
    _register(lim, first)
    key, before = _keyfile(first), _keyfile(first).read_bytes()
    blockdev.detach(first)
    second = single("second")
    assert second.device == first.device
    _register(lim, second)

    assert key.read_bytes() == before
    assert blockdev.unlocks_with_keyfile(second.partition_path, _keyfile(second))
    names = [row[0] for row in blockdev.table_rows(luks.CRYPTTAB_PATH)]
    assert len(names) == len(set(names))


def _register_like_an_older_lim(drive: blockdev.Drive) -> list[str]:
    name = f"encrypteddrive-{drive.device.name}"
    key = luks.LUKS_KEY_DIRECTORY / f"{name}.keyfile"
    luks.LUKS_KEY_DIRECTORY.mkdir(mode=0o700, exist_ok=True)
    key.write_bytes(b"k" * luks.KEY_BYTES)
    blockdev.run(
        ["cryptsetup", "luksAddKey", *blockdev.LUKS_FLAGS, drive.partition_path, str(key)],
        stdin_text=f"{blockdev.THROWAWAY_LUKS_PHRASE}\n",
    )
    uuid = blockdev.blkid(drive.partition_path, "UUID")
    with luks.CRYPTTAB_PATH.open("a") as crypttab:
        crypttab.write(f"{name} UUID={uuid} {key} luks\n")
    with luks.FSTAB_PATH.open("a") as fstab:
        fstab.write(f"/dev/mapper/{name} /media/{name} btrfs   defaults   0       2\n")
    return [name, f"UUID={uuid}", str(key)]


def test_an_installation_of_an_older_lim_keeps_its_names_and_gets_nofail(lim, single):
    drive = single("old")
    row = _register_like_an_older_lim(drive)
    slots = blockdev.key_slots(drive.partition_path)

    outcome = lim("single-boot", [select(drive)])

    assert [*row, "luks,nofail"] in blockdev.table_rows(luks.CRYPTTAB_PATH)
    mapper, folder = f"/dev/mapper/{row[0]}", f"/media/{row[0]}"
    fstab = blockdev.table_rows(luks.FSTAB_PATH)
    assert [mapper, folder, "btrfs", f"defaults,{tables.SURVIVES_FSTAB}", "0", "2"] in fstab
    assert sum(1 for line in fstab if line[0] == mapper) == 1
    assert outcome.output.count("Changing the line") == 2
    assert blockdev.key_slots(drive.partition_path) == slots
    lim("mount", [select(drive), passphrase_after(OPEN)])
    assert (blockdev.MEDIA / row[0] / blockdev.PAYLOAD_NAME).read_text() == "written on old\n"


def test_two_drives_an_older_lim_gave_one_name_are_told_apart(lim, single):
    drive = single("victim")
    row = _register_like_an_older_lim(drive)
    with luks.CRYPTTAB_PATH.open("a") as crypttab:
        crypttab.write(f"{row[0]} UUID=another-disk {row[2]} luks\n")
    before = luks.CRYPTTAB_PATH.read_text()

    with pytest.raises(AssertionError, match="Remove this line and start again:") as refused:
        lim("single-boot", [select(drive)])
    assert " ".join(row) in str(refused.value)

    assert luks.CRYPTTAB_PATH.read_text() == before
    kept = [line for line in before.splitlines(keepends=True) if row[1] not in line]
    luks.CRYPTTAB_PATH.write_text("".join(kept))
    outcome = lim("single-boot", [select(drive), passphrase_after(ADD_KEY)])
    assert outcome.output.count("still stops the start") == 2
    lim("mount", [select(drive), passphrase_after(OPEN)])
    folder = blockdev.lasting_name(drive.partition_path)
    payload = blockdev.MEDIA / folder / blockdev.PAYLOAD_NAME
    assert payload.read_text() == "written on victim\n"


def test_a_drive_made_with_the_uuid_of_a_mounted_one_never_closes_that_one(lim, single):
    original, twin = single("original"), single("twin")
    opened = blockdev.mapper_path("lim-e2e-opened")
    blockdev.luks_open(original.partition_path, "lim-e2e-opened")
    uuid = blockdev.blkid(opened, "UUID")
    blockdev.run(["cryptsetup", "close", "lim-e2e-opened"], stdin_text=None)
    blockdev.luks_open(twin.partition_path, "lim-e2e-opened")
    blockdev.run(["mkfs.btrfs", "-q", "-f", "-U", uuid, opened], stdin_text=None)
    blockdev.run(["cryptsetup", "close", "lim-e2e-opened"], stdin_text=None)

    lim("mount", [select(original), passphrase_after(OPEN)])
    blockdev.luks_open(twin.partition_path, "lim-e2e-opened")
    with pytest.raises(AssertionError, match="is no part of the volume on"):
        lim("mount", [select(twin)])
    lim("umount", [select(twin)])

    assert blockdev.mappings(twin) == []
    folder = blockdev.MEDIA / blockdev.lasting_name(original.partition_path)
    assert blockdev.mounts_of(folder.name) == [str(folder)]
    assert (folder / blockdev.PAYLOAD_NAME).read_text() == "written on original\n"


def _mount_options(lim, drive: blockdev.Drive, folder: Path) -> set[str]:
    lim("mount", [select(drive), passphrase_after(OPEN)])
    shown = blockdev.run(["findmnt", "-no", "OPTIONS", str(folder)], stdin_text=None).stdout
    lim("umount", [select(drive)])
    return set(shown.strip().split(","))


def test_a_drive_with_the_copied_luks_uuid_of_a_registered_one_brings_no_root_programs(lim, single):
    original, copy = single("original"), single("copy")
    _register(lim, original)
    folder = blockdev.MEDIA / blockdev.lasting_name(original.partition_path)
    uuid = blockdev.blkid(original.partition_path, "UUID")
    assert not {"nosuid", "nodev"} & _mount_options(lim, original, folder)

    blockdev.detach(original)
    rename = ["cryptsetup", "luksUUID", "--batch-mode", "--uuid", uuid, copy.partition_path]
    blockdev.run(rename, stdin_text=None)
    assert {"nosuid", "nodev"} <= _mount_options(lim, copy, folder)
