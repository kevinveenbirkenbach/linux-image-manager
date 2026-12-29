from dataclasses import replace
from pathlib import Path

import pytest

from lim.core.errors import LimError
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.initramfs.update import guard
from lim.image.initramfs.update import run as boot_update
from lim.image.security.tang.options import NO_TANG
from tests.unit.image.initramfs._boot_update_image import make_options, new_key_file
from tests.unit.image.initramfs.remote._fakes import FULL_LISTING, ROOT_ENTRY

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
    _remove(image)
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
        _remove(image)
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
