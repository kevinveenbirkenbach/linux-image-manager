import pytest

from lim.core.errors import LimError
from lim.image.security.tamper import verdict, watcher
from lim.image.security.tang.hashes import Difference
from tests.unit.image.initramfs._boot_update_image import WatchedImage

CURRENT = {
    "initramfs-linux.img": "1" * 64,
    "boot.scr": "2" * 64,
    "dtbs/bcm2711-rpi-4-b.dtb": "3" * 64,
    "Image": "4" * 64,
}
SHIPPED = set(CURRENT.items())
pytestmark = pytest.mark.usefixtures("fake_runner")


@pytest.fixture
def image(tmp_path, home, monkeypatch):
    return WatchedImage(tmp_path, home, monkeypatch)


def test_without_a_left_behind_record_every_mismatch_is_tamper():
    difference = Difference(changed=("Image",), added=(), removed=("old.dtb",))
    found = verdict.classify(difference, CURRENT, None)
    assert found == verdict.Verdict(("Image", "old.dtb"), (), ())


def test_with_a_left_behind_record_each_path_gets_its_rule():
    difference = Difference(
        changed=("initramfs-linux.img", "boot.scr", "Image"),
        added=("dtbs/bcm2711-rpi-4-b.dtb",),
        removed=("gone.dtb",),
    )
    found = verdict.classify(difference, CURRENT, SHIPPED - {("Image", "4" * 64)})
    assert found == verdict.Verdict(
        tamper=("Image", "boot.scr", "gone.dtb"),
        failed_update=("initramfs-linux.img",),
        explained=("dtbs/bcm2711-rpi-4-b.dtb",),
    )


def test_an_accepted_initramfs_that_no_rebuild_writes_may_lack_the_disk(
    image, monkeypatch, fake_runner
):
    monkeypatch.setattr(image.backend, "rebuild_initramfs", lambda _root: None)
    fake_runner.outputs["lsinitramfs"] = "usr/sbin/dropbear\n"
    (image.boot / "initramfs8").write_bytes(b"the operator keeps it")
    image.update("initramfs8")
    assert image.stored() == image.current()


def test_an_offline_update_prints_its_tamper_report_and_sends_nothing(image, monkeypatch):
    sent: list[tuple] = []
    monkeypatch.setattr(watcher, "send", lambda _root, *report: sent.append(report))
    (image.boot / "kernel8.img").write_bytes(b"evil kernel")
    with pytest.raises(LimError, match=r"Tamper report: the boot files kernel8\.img differ"):
        image.update()
    assert sent == []
