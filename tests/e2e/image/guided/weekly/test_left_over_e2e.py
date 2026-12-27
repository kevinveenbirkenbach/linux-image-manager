import subprocess
from pathlib import Path

import pytest

from tests.e2e.image import answers, blockdev, prerequisites
from tests.e2e.image.guided import build
from tests.e2e.image.guided.weekly import _build, _stand_in
from tests.e2e.image.guided.weekly.checks import _disk, _systems
from tests.e2e.image.source import artifacts

pytestmark = [
    pytest.mark.e2e_root,
    prerequisites.root_tools(),
    prerequisites.raspberry_chroot(),
]


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "linux-image-manager-left/root"
    folder.mkdir(parents=True)
    return folder


def _found(device: str, root: str) -> str:
    with pytest.raises(AssertionError) as found:
        _build.assert_nothing_is_left(device, root)
    return str(found.value)


def test_a_process_of_the_image_is_found(target, root):
    (root / "busybox").write_bytes(artifacts.static_busybox().read_bytes())
    (root / "busybox").chmod(0o755)
    _build.assert_nothing_is_left(target, str(root))
    program = ["/busybox", "sh", "-c", "echo started; exec /busybox sleep 60"]
    left = subprocess.Popen(["chroot", str(root), *program], stdout=subprocess.PIPE)
    try:
        left.stdout.readline()
        assert _found(target, str(root)).endswith(f"the process {left.pid}")
    finally:
        left.kill()
        left.communicate()


def test_a_mount_of_the_image_is_found(target, root):
    blockdev.value(["mount", "-t", "tmpfs", "none", str(root)])
    try:
        assert _found(target, str(root)).endswith(f"the mount {root}")
    finally:
        blockdev.value(["umount", str(root)])


def test_an_open_mapping_of_the_disk_is_found(target, root):
    _stand_in.encrypt(target, answers.LUKS_PHRASE)
    with blockdev.unlocked(target, answers.LUKS_PHRASE, "lim-e2e-left"):
        assert _found(target, str(root)).endswith("the open mapping lim-e2e-left crypt")


def test_a_failed_build_tells_what_it_left(monkeypatch, target, root):
    def fails(_order, _steps):
        blockdev.value(["mkfs.ext4", "-q", target])
        blockdev.value(["mount", target, str(root)])
        raise AssertionError("[INFO]: Unpacking...\n")

    monkeypatch.setattr(build, "run_guided", fails)
    with pytest.raises(AssertionError) as failed:
        _build.run(build.Order("nobody", target, [], {}, 0), [])
    assert str(failed.value).endswith(f"it printed no error, it left the mount {root}")


def test_a_root_that_is_not_encrypted_is_refused(target, tmp_path):
    _stand_in.partition(target)
    assert Path(f"{target}p2").is_block_device()
    with (
        pytest.raises(AssertionError, match=f"the root partition {target}p2 is not LUKS"),
        _disk.opened(_systems.ARCH, build.Order("nobody", target, [], {}, 0), tmp_path),
    ):
        pytest.fail("the disk was opened")
