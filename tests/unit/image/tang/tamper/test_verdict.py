from lim.image.security.tamper import verdict
from lim.image.security.tang.hashes import Difference

CURRENT = {
    "initramfs-linux.img": "1" * 64,
    "boot.scr": "2" * 64,
    "dtbs/bcm2711-rpi-4-b.dtb": "3" * 64,
    "Image": "4" * 64,
}
SHIPPED = set(CURRENT.items())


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
