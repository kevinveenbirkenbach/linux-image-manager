import contextlib
from dataclasses import replace
from pathlib import Path

import pytest

from lim.core.errors import LimError
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.initramfs.update import guard
from lim.image.initramfs.update import run as boot_update
from lim.image.security.tang import hashes
from lim.image.security.tang.options import NO_TANG
from tests.unit.image.initramfs._boot_update_image import make_options, new_key_file
from tests.unit.image.initramfs.remote._fakes import FULL_LISTING, ROOT_ENTRY
from tests.unit.image.tang.tamper.conftest import watch_image

DROPBEAR = "usr/sbin/dropbear\nroot-Ab12/.ssh/authorized_keys\n"
WITHOUT_DROPBEAR = FULL_LISTING.replace(DROPBEAR, "")
REMOVAL = replace(NO_TANG, remove=True)


@pytest.fixture
def listed(image, fake_runner, monkeypatch):
    (Path(image.session.boot_bind_target()) / "initramfs8").write_bytes(b"old initramfs")

    def holds(before, after):
        fake_runner.outputs["lsinitramfs"] = before
        image.at_rebuild(monkeypatch, lambda: fake_runner.outputs.update(lsinitramfs=after))

    return holds


def _remove(image, **flags):
    boot_update.update_image(make_options(**flags), image.session, image.backend, REMOVAL)


def test_a_disk_that_never_had_dropbear_loses_its_tang_binding(image, listed, capsys):
    listed(before=WITHOUT_DROPBEAR, after=WITHOUT_DROPBEAR)
    _remove(image, auto_confirm=True)
    assert image.unbound() == [1]
    assert sorted(image.luks.slots) == [0]
    told = capsys.readouterr().out
    assert "cannot be unlocked from afar" in told
    assert "holds the unlock entries" not in told


@pytest.mark.parametrize(
    ("before", "after", "lacks"),
    [
        (FULL_LISTING, WITHOUT_DROPBEAR, "dropbear, authorized_keys"),
        ("", WITHOUT_DROPBEAR, "dropbear, authorized_keys"),
        (WITHOUT_DROPBEAR, WITHOUT_DROPBEAR.replace(ROOT_ENTRY, ""), "the encrypted root"),
    ],
    ids=["dropbear got lost", "nothing known of before", "the disk itself got lost"],
)
def test_a_removal_that_loses_a_way_to_open_the_disk_is_refused(
    image, listed, before, after, lacks
):
    listed(before=before, after=after)
    with pytest.raises(LimError, match=f"lacks {lacks}"):
        _remove(image, auto_confirm=True)
    assert image.unbound() == []


def test_one_image_with_dropbear_is_enough_to_need_it(image, listed, fake_runner, monkeypatch):
    (Path(image.session.boot_bind_target()) / "initramfs_2712").write_bytes(b"old initramfs")
    fake_runner.outputs["initramfs_2712"] = FULL_LISTING
    listed(before=WITHOUT_DROPBEAR, after=WITHOUT_DROPBEAR)
    image.at_rebuild(monkeypatch, lambda: fake_runner.outputs.pop("initramfs_2712"))
    with pytest.raises(LimError, match="lacks dropbear"):
        _remove(image)
    assert image.unbound() == []


@pytest.mark.parametrize(
    "asks", ["hooks/encryptssh", "hooks/encrypt", "usr/bin/systemd-cryptsetup"]
)
def test_arch_may_lack_dropbear_only_when_something_asks_for_the_passphrase(
    tmp_path, fake_runner, capsys, asks
):
    backend, boot = MkinitcpioBackend(), tmp_path / "boot"
    boot.mkdir()
    (boot / "initramfs-linux.img").write_bytes(b"initramfs")
    fake_runner.outputs["lsinitcpio"] = f"hooks/udev\n{asks}\n"
    absent = guard.absent_before(backend, tmp_path, boot, needed=False)
    as_before = guard.AsBefore(frozenset(), absent)
    guard.require_unlock_entries(backend, tmp_path, boot, tor=False, as_before=as_before)
    assert "type the passphrase at the device" in capsys.readouterr().out
    for listing in ("hooks/udev\n", ""):
        fake_runner.outputs["lsinitcpio"] = listing
        with pytest.raises(LimError, match="lacks the hook that asks for the passphrase"):
            guard.require_unlock_entries(backend, tmp_path, boot, tor=False, as_before=as_before)


def test_an_initramfs_that_cannot_be_listed_counts_as_one_with_dropbear(
    image, listed, fake_runner, monkeypatch
):
    listed(before=WITHOUT_DROPBEAR, after=WITHOUT_DROPBEAR)
    answer, broken = fake_runner.output, ["the first image"]

    def output(cmd, **options):
        if "lsinitramfs" in cmd and broken:
            raise LimError(f"cannot list {broken.pop()}")
        return answer(cmd, **options)

    monkeypatch.setattr(fake_runner, "output", output)
    with pytest.raises(LimError, match="lacks dropbear"):
        _remove(image)
    assert image.unbound() == []


def test_a_removal_that_also_brings_an_unlock_key_needs_dropbear(image, listed, tmp_path):
    listed(before=WITHOUT_DROPBEAR, after=WITHOUT_DROPBEAR)
    with pytest.raises(LimError, match="lacks dropbear"):
        _remove(image, authorized_keys=(new_key_file(tmp_path),))
    assert image.unbound() == []


@pytest.fixture
def last_way(image, listed):
    listed(before=WITHOUT_DROPBEAR, after=WITHOUT_DROPBEAR)
    return image


def _written(image):
    home = image.session.root_mount_path.parent / "home"
    return {
        path: path.read_bytes()
        for folder in (image.session.root_mount_path, image.session.boot_mount_path, home)
        for path in folder.rglob("*")
        if path.is_file()
    }


def test_lim_asks_before_it_takes_the_last_way_from_afar(last_way, answers, capsys):
    before = _written(last_way)
    answers("n")
    with pytest.raises(SystemExit) as ended:
        _remove(last_way)
    assert ended.value.code == 0
    assert "Tang is the last way to unlock it from afar" in capsys.readouterr().out
    assert last_way.unbound() == []
    assert _written(last_way) == before
    answers("y")
    _remove(last_way)
    assert last_way.unbound() == [1]


def test_a_removal_without_questions_says_it_and_goes_on(last_way, capsys):
    _remove(last_way, auto_confirm=True)
    assert last_way.unbound() == [1]
    told = capsys.readouterr().out
    assert told.index("Tang is the last way") < told.index("Removing 1 Clevis keyslot")


@pytest.fixture
def check_removal(image, monkeypatch):
    for name in ("decrypt_root_read_only", "mount_partitions_read_only"):
        monkeypatch.setattr(image.session, name, lambda: None)

    def run():
        with contextlib.suppress(SystemExit):
            boot_update._check(make_options(check=True), image.session, REMOVAL)

    return run


@pytest.mark.parametrize("dropbear", [True, False])
def test_the_check_of_a_removal_only_says_that_the_last_way_would_go(
    image, listed, check_removal, capsys, dropbear
):
    listing = FULL_LISTING if dropbear else WITHOUT_DROPBEAR
    listed(before=listing, after=listing)
    before = _written(image)
    check_removal()
    assert ("Tang is the last way" in capsys.readouterr().out) != dropbear
    assert image.unbound() == []
    assert _written(image) == before


@pytest.mark.usefixtures("last_way")
def test_the_check_says_when_it_cannot_read_the_initramfs(
    check_removal, fake_runner, monkeypatch, capsys
):
    def output(cmd, **_options):
        raise LimError(f"cannot run {cmd[-1]}\x1b[2J")

    monkeypatch.setattr(fake_runner, "output", output)
    check_removal()
    told = capsys.readouterr().out
    assert "cannot say whether Tang is the last way" in told
    assert "takes it for one with dropbear" not in told
    assert "\x1b[2J" not in told


def test_the_check_of_a_removal_reads_no_initramfs_of_a_changed_boot_partition(
    last_way, check_removal, fake_runner
):
    boot = last_way.session.boot_mount_path
    stored = watch_image(last_way.session.root_mount_path, Path("/boot/firmware"))
    hashes.write(stored, hashes.hash_boot_dir(boot))
    (boot / "config.txt").write_text("changed by somebody\n")
    with pytest.raises(LimError, match=r"Tamper report: the boot files config\.txt differ"):
        check_removal()
    assert fake_runner.find("lsinitramfs") == []


def test_a_disk_that_tang_never_opened_loses_no_way_and_gets_no_question(last_way, capsys):
    last_way.luks.slots.pop(1)
    _remove(last_way)
    assert "Tang is the last way" not in capsys.readouterr().out
