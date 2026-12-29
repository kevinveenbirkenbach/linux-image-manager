import stat
from types import SimpleNamespace

import pytest

from tests.e2e.image import _answers, _blockdev, _prerequisites
from tests.e2e.image.guided import _guided_build, _leftovers
from tests.e2e.image.guided.raspios import _boot_side as boot_side
from tests.e2e.image.source import _raspios as raspios

pytestmark = [pytest.mark.e2e_root, _prerequisites.root_tools(), _prerequisites.raspberry_chroot()]

ADMINISTRATOR = "administrator"
CHANGED_SETTINGS = "etc/default/raspberrypi-sys-mods"


@pytest.fixture
def finished(bench, target, tmp_path):
    bench.images.mkdir(parents=True)
    image = bench.images / bench.world.disk_image
    raspios.image_xz(image, tmp_path, ())
    bench.world.publish_disk(b"", image.read_bytes())
    public_key = bench.public_key("id_ed25519", _guided_build.PUBLIC_KEY)
    with _leftovers.ended(target):
        outcome = bench.run_with_own_pins(
            ["--type", "image"], _answers.retropie_image(target, str(public_key))
        )
        assert outcome.returncode == 0, outcome.output
        assert _leftovers.mounts(target) + _leftovers.mappings(target) == [], outcome.output
    assert bench.world.downloaded() == []
    with (
        _blockdev.mounted_with("ro", f"{target}p1", tmp_path / "boot") as boot,
        _blockdev.mounted_with("ro", f"{target}p2", tmp_path / "root") as root,
    ):
        yield SimpleNamespace(boot=boot, root=root)


def _packages(finished):
    info = finished.root / "var/lib/dpkg/info"
    controls = [path.read_text().splitlines() for path in info.glob("*.control")]
    return {name.split()[1]: version.split()[1] for name, version, *_ in controls}


def _newest_version(package):
    control = (raspios.RASPIOS / "archive" / package / "DEBIAN/control").read_text()
    return control.splitlines()[1].split()[1]


def test_image_updates_debian_and_sets_the_user_up(finished):
    assert (finished.root / "etc/hostname").read_text().strip() == _answers.HOSTNAME
    assert (finished.boot / "ssh").is_file()
    _, _, uid, _, _, home, shell = boot_side.account(finished, "passwd", ADMINISTRATOR)
    assert (home.rstrip("/"), shell) == (f"/home/{ADMINISTRATOR}", "/bin/bash")
    keys = finished.root / home.lstrip("/") / ".ssh/authorized_keys"
    assert keys.read_text() == _guided_build.PUBLIC_KEY
    assert {path.stat().st_uid for path in (keys, keys.parent.parent)} == {int(uid)}
    assert "\npi:" not in (finished.root / "etc/passwd").read_text()
    boot_side.assert_ssh_takes_only_keys(finished)
    for user in (ADMINISTRATOR, "root"):
        boot_side.assert_has_password(finished, user, _answers.LOGIN_PHRASE)
    sudoers = finished.root / "etc/sudoers.d" / ADMINISTRATOR
    assert sudoers.read_text() == f"{ADMINISTRATOR} ALL=(ALL:ALL) ALL\n"
    modes = [stat.S_IMODE(path.stat().st_mode) for path in (keys.parent, keys, sudoers)]
    assert modes == [0o700, 0o600, 0o440]

    sys_mods = _packages(finished)["raspberrypi-sys-mods"]
    assert sys_mods == _newest_version("raspberrypi-sys-mods")
    kept = (raspios.RASPIOS / "system" / CHANGED_SETTINGS).read_text()
    assert (finished.root / CHANGED_SETTINGS).read_text() == kept
