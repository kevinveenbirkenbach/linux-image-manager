import pytest

from lim.image.initramfs.update import run as boot_update
from lim.image.security.tang.options import NO_TANG
from tests.unit.image.initramfs._boot_update_image import make_options
from tests.unit.image.initramfs.files._open_image import mode

pytestmark = pytest.mark.usefixtures("home", "planned", "quiet_signals")

LISTED = "changed  /boot/initrd.img-6.6-v8"


def _check():
    with pytest.raises(SystemExit):
        boot_update.run_boot_update(make_options(check=True), NO_TANG)


def _update():
    boot_update.run_boot_update(make_options(), NO_TANG)


@pytest.mark.usefixtures("plugged")
@pytest.mark.parametrize("start", [_check, _update])
def test_an_open_initrd_beside_the_boot_partition_is_listed(capsys, start):
    start()
    assert LISTED in capsys.readouterr().out


@pytest.mark.parametrize("start", [_check, _update])
def test_an_initrd_on_the_boot_partition_is_left_to_its_mount_options(plugged, capsys, start):
    root, initrd = plugged
    (root / "boot/firmware").rmdir()
    start()
    assert LISTED not in capsys.readouterr().out
    assert mode(initrd) == 0o644
