import multiprocessing
import os
import secrets
from types import SimpleNamespace

import pytest

from lim.image.initramfs import old_keys
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.update import register, running
from tests.unit.image.initramfs._boot_update_image import KEPT_ONION, make_options
from tests.unit.image.initramfs.files._open_image import (
    CLOSED_FSTAB,
    CONF,
    FSTAB,
    HOST_KEY,
    ONION_KEY,
    ROOT_LINE,
    advised,
    leave_open,
)
from tests.unit.image.initramfs.remote._fakes import (
    FULL_LISTING,
    LOCAL_MODE,
    RECEIVED_KEY,
    rebuilds_images,
    running_root,
)

BOTH = ["--rotate-host-keys", "--rotate-onion"]
KILLED = 137


def _show_the_rights_of_the_mount(backend, root):
    mask = os.umask(0)
    os.umask(mask)
    for image in backend.initramfs_images(root, running.boot_dir(root)):
        image.chmod(0o666 & ~mask)


def _mount_decides_the_rights(monkeypatch):
    rebuild = InitramfsToolsBackend.rebuild_initramfs

    def rebuild_on_the_mount(backend, root):
        rebuild(backend, root)
        _show_the_rights_of_the_mount(backend, root)

    monkeypatch.setattr(InitramfsToolsBackend, "rebuild_initramfs", rebuild_on_the_mount)


@pytest.fixture
def closed_device(tmp_path, monkeypatch, fake_runner):
    def rotate(_backend, root):
        (root / HOST_KEY).write_bytes(b"new" + (root / HOST_KEY).read_bytes())

    _backend, root = running_root(tmp_path)
    (root / CONF).write_text("UMASK=0077\n")
    (root / FSTAB).write_text(CLOSED_FSTAB)
    fake_runner.outputs["lsinitramfs"] = FULL_LISTING
    rebuilds_images(monkeypatch)
    _mount_decides_the_rights(monkeypatch)
    (tmp_path / "answer-key").write_text(RECEIVED_KEY)
    monkeypatch.setattr(register, "KEY_FILE", tmp_path / "answer-key")
    monkeypatch.setattr(register, "REQUEST_FILE", tmp_path / "request-token")
    monkeypatch.setattr(InitramfsToolsBackend, "rotate_host_keys", rotate)
    monkeypatch.setattr(running, "ROOT", root)
    monkeypatch.setattr(running, "BACKUP_PARENT", tmp_path / "backups")
    monkeypatch.setattr(running, "_require_mounted_boot", lambda _root: None)
    return root


@pytest.fixture
def device(closed_device):
    leave_open(closed_device)
    return closed_device


@pytest.fixture
def restart():
    before = os.umask(0o022)

    def closed_from_now_on():
        os.umask(0o077)
        _show_the_rights_of_the_mount(InitramfsToolsBackend(), running.ROOT)

    yield closed_from_now_on
    os.umask(before)


def _run(**flags):
    register.REQUEST_FILE.write_text(secrets.token_hex(16))
    running.run_running_system(make_options(**flags), LOCAL_MODE)


def test_keys_that_were_replaced_before_the_restart_have_to_be_replaced_again(
    device, restart, capsys
):
    _run()
    assert advised(capsys) == BOTH
    _run(rotate_host_keys=True)
    assert advised(capsys) == BOTH
    restart()
    _run()
    assert advised(capsys) == BOTH
    _run(rotate_host_keys=True)
    assert advised(capsys) == ["--rotate-onion"]
    (device / ONION_KEY).write_bytes(b"new onion key")
    _run(check=True)
    assert advised(capsys) == []


@pytest.mark.usefixtures("device")
def test_the_check_of_a_running_device_advises_too(restart, capsys):
    restart()
    _run()
    capsys.readouterr()
    _run(check=True)
    assert advised(capsys) == BOTH


@pytest.mark.usefixtures("closed_device")
def test_a_device_that_lim_never_found_open_gets_no_advice(restart, capsys):
    restart()
    _run()
    assert advised(capsys) == []


@pytest.mark.usefixtures("closed_device")
def test_closed_settings_that_do_not_count_yet_are_no_excuse(restart, capsys):
    _run(rotate_host_keys=True)
    assert advised(capsys) == ["--rotate-host-keys"]
    restart()
    _run(rotate_host_keys=True)
    assert advised(capsys) == []


@pytest.mark.usefixtures("restart")
def test_a_kill_right_after_the_rebuild_does_not_lose_the_advice(
    closed_device, monkeypatch, capsys
):
    rebuild = InitramfsToolsBackend.rebuild_initramfs

    def rebuild_and_die(backend, root):
        rebuild(backend, root)
        os._exit(KILLED)

    _run()
    capsys.readouterr()
    monkeypatch.setattr(InitramfsToolsBackend, "rebuild_initramfs", rebuild_and_die)
    fork = multiprocessing.get_context("fork")
    process = fork.Process(target=_run, kwargs={"rotate_host_keys": True})
    process.start()
    process.join()
    assert process.exitcode == KILLED
    old_keys.advise(InitramfsToolsBackend(), closed_device)
    said = capsys.readouterr()
    assert "Run boot-update once more" in said.out
    assert "with --rotate-host-keys." in " ".join(said.out.split())
    monkeypatch.setattr(InitramfsToolsBackend, "rebuild_initramfs", rebuild)
    _run()
    assert "Run boot-update once more" not in capsys.readouterr().out


def test_a_device_without_a_boot_partition_waits_for_no_restart(closed_device, capsys):
    (closed_device / FSTAB).write_text(ROOT_LINE)
    for _ in range(2):
        _run(rotate_host_keys=True)
        assert advised(capsys) == []


def test_an_image_that_the_mount_gives_to_another_account_is_open(closed_device, monkeypatch):
    given = SimpleNamespace(st_mode=0o100700, st_uid=closed_device.stat().st_uid + 1)
    image = SimpleNamespace(stat=lambda: given)
    backend = InitramfsToolsBackend()
    monkeypatch.setattr(backend, "initramfs_images", lambda *_folders: [image])
    old_keys.note_while_open(backend, closed_device, closed_device / "boot/firmware")
    assert HOST_KEY in (closed_device / old_keys.NOTED).read_text()


@pytest.mark.usefixtures("device")
def test_the_result_is_told_before_the_advice_can_fail(monkeypatch, capsys):
    def fail(*_args):
        raise OSError("read error")

    monkeypatch.setattr(old_keys, "advise", fail)
    with pytest.raises(OSError, match="read error"):
        _run()
    answer = register.answered(capsys.readouterr().out, RECEIVED_KEY)
    assert answer["onion"] == KEPT_ONION
