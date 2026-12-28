import shlex

import pytest

from lim.core.errors import LimError
from lim.image.security.tang import hashes
from tests.unit.image.initramfs._boot_update_image import WatchedImage
from tests.unit.image.initramfs.files.test_killed_write import (
    ROOM,
    _half_written,
    _killed_when_a_file_reaches_the_room,
)
from tests.unit.image.initramfs.remote._fakes import (
    FULL_LISTING,
    Watched,
    rebuilds_images,
)


def test_a_killed_cmdline_write_leaves_a_file_that_the_next_update_names_to_delete(
    tmp_path, home, fake_runner, monkeypatch
):
    fake_runner.outputs["lsinitramfs"] = FULL_LISTING
    image = WatchedImage(tmp_path, home, monkeypatch)
    cmdline = image.boot / "cmdline.txt"
    text = f"root=/dev/mapper/x note={'long' * ROOM}"
    cmdline.write_text(text)
    hashes.write(image.hash_file, hashes.hash_boot_dir(image.boot))

    def add_the_clock():
        image.backend.enable_tor_boot(image.root, image.boot)

    assert _killed_when_a_file_reaches_the_room(add_the_clock)
    [leftover] = _half_written(image.boot)
    assert cmdline.read_text() == text

    with pytest.raises(LimError) as excinfo:
        image.update()
    message = str(excinfo.value)
    assert f"/boot/firmware/{leftover.name}" in message
    assert "delete" in message.lower()
    assert not image.backed_up()

    leftover.unlink()
    image.update()
    assert image.stored() == image.current()


def test_only_lim_leftover_files_are_named_as_deletable(tmp_path, home, fake_runner, monkeypatch):
    fake_runner.outputs["lsinitramfs"] = FULL_LISTING
    image = WatchedImage(tmp_path, home, monkeypatch)
    (image.boot / "kernel8.img").write_bytes(b"evil kernel")
    with pytest.raises(LimError) as excinfo:
        image.update()
    assert "killed lim run" not in str(excinfo.value)

    (image.boot / ".lim-deadbeef").write_bytes(b"half")
    with pytest.raises(LimError) as excinfo:
        image.update()
    message = str(excinfo.value)
    assert "/boot/firmware/.lim-deadbeef" in message
    assert "/boot/firmware/kernel8.img" not in message


@pytest.mark.usefixtures("fake_runner")
def test_a_leftover_cannot_pass_for_another_file(tmp_path, home, monkeypatch):
    image = WatchedImage(tmp_path, home, monkeypatch)
    leftover = image.boot / ".lim-a, /etc/lim/.lim-b; reboot"
    leftover.parent.mkdir(parents=True)
    leftover.write_bytes(b"half")
    with pytest.raises(LimError) as excinfo:
        image.update()
    advice = str(excinfo.value).partition("If a killed lim run left ")[2]
    advised = shlex.split(advice.partition(" behind")[0])
    assert advised == ["/boot/firmware/.lim-a, /etc/lim/.lim-b; reboot"]


@pytest.mark.usefixtures("fake_runner")
@pytest.mark.parametrize("name", [".lim-a\\b", ".lim-a\nb", "a\\b/.lim-c"])
def test_no_path_is_named_to_delete_that_lies_elsewhere(tmp_path, home, monkeypatch, name):
    image = WatchedImage(tmp_path, home, monkeypatch)
    leftover = image.boot / name
    leftover.parent.mkdir(exist_ok=True)
    leftover.write_bytes(b"half")
    with pytest.raises(LimError, match="Tamper report") as excinfo:
        image.update()
    assert "killed lim run" not in str(excinfo.value)


def test_a_linked_lim_temp_file_is_not_named_as_a_leftover(
    tmp_path, home, fake_runner, monkeypatch
):
    fake_runner.outputs["lsinitramfs"] = FULL_LISTING
    image = WatchedImage(tmp_path, home, monkeypatch)
    (image.boot / ".lim-linked").symlink_to("kernel8.img")
    with pytest.raises(LimError) as excinfo:
        image.update()
    assert "killed lim run" not in str(excinfo.value)


def test_a_running_system_update_names_a_leftover_temp_file_to_delete(
    tmp_path, fake_runner, monkeypatch
):
    rebuilds_images(monkeypatch)
    fake_runner.outputs["lsinitramfs"] = FULL_LISTING
    watched = Watched(tmp_path)
    (watched.boot / ".lim-ab12cd34").write_bytes(b"half")
    with pytest.raises(LimError) as excinfo:
        watched.update()
    message = str(excinfo.value)
    assert "/boot/firmware/.lim-ab12cd34" in message
    assert "delete" in message.lower()
    assert not watched.backups.exists()
