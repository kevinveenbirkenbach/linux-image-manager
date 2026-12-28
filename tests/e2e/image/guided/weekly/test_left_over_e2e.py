import contextlib
import subprocess
from pathlib import Path

import pytest

from tests.e2e.image import _answers, _blockdev, _prerequisites
from tests.e2e.image.guided import _guided_build
from tests.e2e.image.guided.weekly import _build, _stand_in
from tests.e2e.image.guided.weekly.checks import _disk, _shipped_keys, _systems
from tests.e2e.image.source import _artifacts

pytestmark = [
    pytest.mark.e2e_root,
    _prerequisites.root_tools(),
    _prerequisites.raspberry_chroot(),
]

SMALL_CARD = 64 << 20


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "linux-image-manager-left/root"
    folder.mkdir(parents=True)
    return folder


def _downloaded_image(folder: Path) -> Path:
    image = folder / "downloaded.img"
    with _blockdev.loop_device(image, SMALL_CARD) as device:
        _stand_in.partition(device)
        _blockdev.value(["mkfs.ext4", "-q", f"{device}p2"])
        with _blockdev.mounted_with("rw", f"{device}p2", folder / "filling") as root:
            key = root / _artifacts.STOCK_HOST_KEY
            key.parent.mkdir(parents=True)
            key.write_text("stock host key of the image\n")
    return image


def _found(device: str, root: str) -> str:
    with pytest.raises(AssertionError) as found:
        _build.assert_nothing_is_left(device, root)
    return str(found.value)


def test_a_process_of_the_image_is_found(target, root):
    (root / "busybox").write_bytes(_artifacts.static_busybox().read_bytes())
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
    _blockdev.value(["mount", "-t", "tmpfs", "none", str(root)])
    try:
        assert _found(target, str(root)).endswith(f"the mount {root}")
    finally:
        _blockdev.value(["umount", str(root)])


def test_an_open_mapping_of_the_disk_is_found(target, root):
    _stand_in.encrypt(target, _answers.LUKS_PHRASE)
    with _blockdev.unlocked(target, _answers.LUKS_PHRASE, "lim-e2e-left"):
        assert _found(target, str(root)).endswith("the open mapping lim-e2e-left crypt")


def test_a_failed_build_tells_what_it_left(monkeypatch, target, root):
    def fails(_order, _steps):
        _blockdev.value(["mkfs.ext4", "-q", target])
        _blockdev.value(["mount", target, str(root)])
        raise AssertionError("[INFO]: Unpacking...\n")

    monkeypatch.setattr(_guided_build, "run_guided", fails)
    with pytest.raises(AssertionError) as failed:
        _build.run(_guided_build.Order("nobody", target, [], {}, 0), [])
    assert str(failed.value).endswith(f"it printed no error, it left the mount {root}")


def test_a_root_that_is_not_encrypted_is_refused(target, tmp_path):
    _stand_in.partition(target)
    assert Path(f"{target}p2").is_block_device()
    with (
        pytest.raises(AssertionError, match=f"the root partition {target}p2 is not LUKS"),
        _disk.opened(_systems.ARCH, _guided_build.Order("nobody", target, [], {}, 0), tmp_path),
    ):
        pytest.fail("the disk was opened")


def test_a_loop_device_left_by_reading_the_downloaded_image_is_found(monkeypatch, tmp_path):
    image = _downloaded_image(tmp_path)
    mounted = _blockdev.mounted
    held = []

    @contextlib.contextmanager
    def still_read(device, mountpoint):
        with mounted(device, mountpoint) as root:
            held.append((root / _artifacts.STOCK_HOST_KEY).open("rb"))
            yield root

    monkeypatch.setattr(_blockdev, "mounted", still_read)
    left = r"left on this machine: the loop device /dev/loop\d+$"
    try:
        with pytest.raises(AssertionError, match=left):
            _shipped_keys.in_disk_image(image, tmp_path)
    finally:
        for handle in held:
            handle.close()


def test_a_mount_left_by_reading_the_downloaded_image_is_found(monkeypatch, tmp_path):
    image = _downloaded_image(tmp_path)
    run = _blockdev.run

    def keeps_mounted(argv, stdin):
        return run(["true"] if argv[0] == "umount" else argv, stdin)

    monkeypatch.setattr(_blockdev, "run", keeps_mounted)
    try:
        with pytest.raises(AssertionError) as found:
            _shipped_keys.in_disk_image(image, tmp_path)
        assert str(found.value).endswith(f"the mount {tmp_path / 'shipped-root'}")
    finally:
        monkeypatch.undo()
        _blockdev.detach_backed_by(image)
