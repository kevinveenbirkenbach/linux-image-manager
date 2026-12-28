import pytest

from tests.e2e.image import _blockdev, _prerequisites

pytestmark = [pytest.mark.e2e_root, _prerequisites.root_tools()]

DISK_SIZE = 1 << 24


def test_a_disk_mounted_in_two_places_is_released(tmp_path):
    backing = tmp_path / "disk.img"
    places = [tmp_path / "boot", tmp_path / "root"]
    with _blockdev.loop_device(backing, DISK_SIZE) as device:
        _blockdev.value(["mkfs.ext4", "-q", device])
        for place in places:
            place.mkdir()
            _blockdev.value(["mount", device, str(place)])
    _blockdev.value(["udevadm", "settle"])
    assert [place for place in places if place.is_mount()] == []
    assert _blockdev.value(["losetup", "--associated", str(backing)]) == ""
