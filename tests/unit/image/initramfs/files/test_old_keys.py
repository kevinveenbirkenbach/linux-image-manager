import multiprocessing
import os
import signal

import pytest

from lim.core.errors import LimError
from lim.image.initramfs import keygen, old_keys
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.update import guard
from lim.image.initramfs.update import run as boot_update
from lim.image.security import boot_rights
from lim.image.security.tang.options import NO_TANG
from tests.unit.image.initramfs._boot_update_image import KEPT_ONION, make_options
from tests.unit.image.initramfs.files._open_image import (
    CLOSED_CONF,
    CLOSED_FSTAB,
    CONF,
    FSTAB,
    HOST_KEY,
    ONION_KEY,
    OPEN_CONF,
    OPEN_FSTAB,
    advised,
    mode,
    texts,
)
from tests.unit.image.initramfs.remote._fakes import FULL_LISTING

pytestmark = pytest.mark.usefixtures("home", "fake_runner")

BOTH = ["--rotate-host-keys", "--rotate-onion"]


@pytest.fixture
def update(old_image, monkeypatch):
    backend, session, _image = old_image

    def new_host_keys(_backend, root):
        (root / HOST_KEY).write_bytes(b"new host key")

    def new_onion_keys(root):
        if not (root / ONION_KEY).exists():
            (root / ONION_KEY).parent.mkdir()
            (root / ONION_KEY).write_bytes(b"new onion key")
        (root / ONION_KEY).with_name("hostname").write_text(f"{KEPT_ONION}\n")
        return KEPT_ONION

    monkeypatch.setattr(InitramfsToolsBackend, "rotate_host_keys", new_host_keys)
    monkeypatch.setattr(keygen, "generate_onion_keys", new_onion_keys)

    def run(**flags):
        boot_update.update_image(make_options(**flags), session, backend, NO_TANG)

    return run


def test_every_run_advises_new_keys_until_they_were_replaced(update, capsys):
    for _ in range(3):
        update()
        assert advised(capsys) == BOTH
    update(rotate_host_keys=True)
    assert advised(capsys) == ["--rotate-onion"]
    update()
    assert advised(capsys) == ["--rotate-onion"]
    update(rotate_onion=True)
    assert advised(capsys) == []
    update()
    assert advised(capsys) == []


def test_keys_that_somebody_replaced_by_hand_need_no_advice(old_image, update, capsys):
    _backend, session, _image = old_image
    update()
    assert advised(capsys) == BOTH
    (session.root_mount_path / HOST_KEY).write_bytes(b"made by dropbearkey")
    update()
    assert advised(capsys) == ["--rotate-onion"]


def test_an_old_key_that_somebody_brings_back_is_advised_again(old_image, update, capsys):
    backend, session, _image = old_image
    root = session.root_mount_path
    update()
    (root / HOST_KEY).write_bytes(b"second host key")
    (root / CONF).write_text(OPEN_CONF)
    update(rotate_host_keys=True)
    capsys.readouterr()
    for key in (b"old host key", b"second host key"):
        (root / HOST_KEY).write_bytes(key)
        old_keys.advise(backend, root)
        assert advised(capsys) == BOTH


def test_a_device_that_no_longer_starts_tor_needs_no_new_onion_key(old_image, update, capsys):
    backend, session, _image = old_image
    update()
    for _source, target, _mode in backend.tor_files(session.root_mount_path):
        target.unlink()
    capsys.readouterr()
    old_keys.advise(backend, session.root_mount_path)
    assert advised(capsys) == ["--rotate-host-keys"]


@pytest.mark.parametrize(
    ("fstab_and_conf", "rights"),
    [
        ((OPEN_FSTAB, CLOSED_CONF), 0o600),
        ((CLOSED_FSTAB, OPEN_CONF), 0o600),
        ((CLOSED_FSTAB, CLOSED_CONF), 0o644),
    ],
)
def test_one_open_file_is_enough_for_the_advice(old_image, update, capsys, fstab_and_conf, rights):
    _backend, session, image = old_image
    for name, text in zip((FSTAB, CONF), fstab_and_conf, strict=True):
        (session.root_mount_path / name).write_text(text)
    image.chmod(rights)
    for _ in range(2):
        update()
        assert advised(capsys) == BOTH


def test_a_run_that_closes_the_rights_and_replaces_the_keys_needs_no_advice(update, capsys):
    update(rotate_host_keys=True, rotate_onion=True)
    assert advised(capsys) == []


@pytest.mark.usefixtures("planned", "quiet_signals")
def test_the_check_advises_too_and_writes_nothing(plugged, update, capsys):
    root, _initrd = plugged
    update()
    noted = root / old_keys.NOTED
    before = noted.stat()
    assert mode(noted) == 0o600
    assert advised(capsys) == BOTH
    boot_update.run_boot_update(make_options(check=True), NO_TANG)
    assert advised(capsys) == BOTH
    assert noted.stat() == before


@pytest.fixture
def killed_while_building(old_image, update, capsys):
    backend, _session, _image = old_image

    def run(**flags):
        rebuild = backend.rebuild_initramfs
        backend.rebuild_initramfs = lambda _root: os.kill(os.getpid(), signal.SIGKILL)
        killed = multiprocessing.get_context("fork").Process(target=update, kwargs=flags)
        killed.start()
        killed.join()
        assert killed.exitcode == -signal.SIGKILL
        backend.rebuild_initramfs = rebuild
        capsys.readouterr()

    return run


def test_a_run_that_was_killed_after_it_closed_the_rights_is_no_excuse(
    update, killed_while_building, capsys
):
    killed_while_building()
    update()
    assert advised(capsys) == BOTH


def test_a_replacement_that_was_killed_asks_for_one_more_run(
    old_image, update, killed_while_building, capsys
):
    backend, session, _image = old_image
    root = session.root_mount_path
    update()
    killed_while_building(rotate_host_keys=True, rotate_onion=True)
    old_keys.advise(backend, root)
    assert "Run boot-update once more" in capsys.readouterr().out
    update()
    old_keys.advise(backend, root)
    assert "WARNING" not in capsys.readouterr().out


def test_an_image_that_stays_as_it_was_keeps_the_advice(old_image, update, fake_runner, capsys):
    backend, session, image = old_image
    root = session.root_mount_path
    update()
    old_keys.replacement_starts(backend, root)
    fake_runner.outputs["lsinitramfs"] = FULL_LISTING
    for kept, asks in ((frozenset({"initramfs8"}), True), (frozenset(), False)):
        guard.require_unlock_entries(
            backend, root, image.parent, tor=True, as_before=guard.AsBefore(kept, frozenset())
        )
        capsys.readouterr()
        old_keys.advise(backend, root)
        assert ("Run boot-update once more" in capsys.readouterr().out) is asks


def test_a_run_that_is_undone_leaves_no_note(old_image, update, monkeypatch, capsys):
    backend, session, _image = old_image
    monkeypatch.setattr(backend, "rebuild_initramfs", lambda _root: None)
    with pytest.raises(LimError, match="untouched"):
        update()
    assert advised(capsys) == []
    assert not (session.root_mount_path / old_keys.NOTED).exists()
    assert texts(session.root_mount_path) == (OPEN_FSTAB, OPEN_CONF)


def test_a_linked_folder_of_lim_is_refused_before_anything_is_written(old_image, tmp_path):
    backend, session, _image = old_image
    root, outside = session.root_mount_path, tmp_path / "outside"
    outside.mkdir()
    (root / "etc/lim").symlink_to(outside)
    with pytest.raises(LimError, match="Refusing to follow the symlink"):
        boot_rights.close(backend, root, root / "boot/firmware")
    assert list(outside.iterdir()) == []
    assert texts(root) == (OPEN_FSTAB, OPEN_CONF)


def test_a_key_behind_a_link_out_of_the_image_is_not_read(old_image, update, tmp_path, capsys):
    _backend, session, _image = old_image
    key = session.root_mount_path / HOST_KEY
    key.rename(tmp_path / "key")
    key.symlink_to(tmp_path / "key")
    update()
    assert advised(capsys) == ["--rotate-onion"]


def test_a_key_that_links_to_itself_does_not_stop_the_update(old_image, update, capsys):
    _backend, session, _image = old_image
    key = session.root_mount_path / HOST_KEY
    key.unlink()
    key.symlink_to(key.name)
    update()
    assert advised(capsys) == ["--rotate-onion"]
