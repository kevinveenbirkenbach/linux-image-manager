import shutil

import pytest

from lim.core import runner, system
from lim.core.device import Device
from lim.core.errors import LimError
from lim.image.acquire import resolver
from lim.image.initramfs.update import backup
from lim.image.session import ImageSession

OWN = "nameserver 192.168.7.1\n"
OF_THE_BUILDER = "nameserver 10.0.0.1\n"
STUB = "../run/systemd/resolve/stub-resolv.conf"


@pytest.fixture
def session(tmp_path, fake_runner, monkeypatch):
    host = tmp_path / "host-resolv.conf"
    host.write_text(OF_THE_BUILDER)
    monkeypatch.setattr(resolver, "HOST_FILE", host)
    monkeypatch.setattr(system, "processes_rooted_in", lambda _root: [])
    run = fake_runner.run

    def really_copy(cmd, **options):
        if cmd[0] == "cp" and "cp" not in fake_runner.failures:
            target = session.root_mount_path / "etc/resolv.conf"
            target.unlink(missing_ok=True)
            shutil.copy(cmd[-2], target)
        return run(cmd, **options)

    monkeypatch.setattr(runner, "run", really_copy)
    session = ImageSession(Device("sda"))
    session.working_folder = tmp_path / "work"
    session.root_mount_path = session.working_folder / "root"
    (session.root_mount_path / "etc").mkdir(parents=True)
    return session


@pytest.fixture
def file(session):
    return session.root_mount_path / "etc/resolv.conf"


def test_the_image_gets_its_own_name_servers_back(session, file):
    file.write_text(OWN)
    file.chmod(0o640)
    session.copy_resolv_conf()
    assert file.read_text() == OF_THE_BUILDER
    session.destructor()
    assert file.read_text() == OWN
    assert file.stat().st_mode & 0o777 == 0o640
    assert [path.name for path in session.working_folder.iterdir()] == ["root"]


def test_a_link_comes_back_as_a_link(session, file):
    file.symlink_to(STUB)
    session.copy_resolv_conf()
    session.destructor()
    assert str(file.readlink()) == STUB


def test_an_image_without_the_file_has_none_afterwards(session, file):
    session.copy_resolv_conf()
    session.destructor()
    assert not file.exists()


def test_a_stop_right_after_the_copy_brings_the_own_file_back(session, file, monkeypatch):
    file.write_text(OWN)
    run = runner.run

    def stopped(cmd, **options):
        run(cmd, **options)
        raise KeyboardInterrupt

    with monkeypatch.context() as stop:
        stop.setattr(runner, "run", stopped)
        with pytest.raises(KeyboardInterrupt):
            session.copy_resolv_conf()
    session.destructor()
    assert file.read_text() == OWN


@pytest.mark.parametrize("written", [None, "", OF_THE_BUILDER[:7]])
def test_a_copy_that_was_cut_off_brings_the_own_file_back(session, file, written):
    file.write_text(OWN)
    session.copy_resolv_conf()
    file.unlink()
    if written is not None:
        file.write_text(written)
    session.destructor()
    assert file.read_text() == OWN


@pytest.fixture
def outside(session, file, tmp_path):
    file.write_text(OWN)
    session.copy_resolv_conf()
    file.unlink()
    file.parent.rmdir()
    folder = tmp_path / "outside"
    folder.mkdir()
    file.parent.symlink_to(folder)
    target = folder / "resolv.conf"
    target.write_text(OF_THE_BUILDER)
    return target


def test_a_folder_that_became_a_link_is_left_alone(session, outside, capsys):
    session.destructor()
    assert outside.read_text() == OF_THE_BUILDER
    assert "Refusing to follow the symlink" in capsys.readouterr().out


def test_boot_update_writes_no_name_servers_through_a_link(session, outside, tmp_path):
    with pytest.raises(LimError, match="Refusing to follow the symlink"):
        backup.restore_resolver(tmp_path, session)
    assert outside.read_text() == OF_THE_BUILDER


def test_name_servers_set_in_the_image_meanwhile_stay(session, file):
    file.write_text(OWN)
    session.copy_resolv_conf()
    file.write_text("nameserver 9.9.9.9\n")
    session.destructor()
    assert file.read_text() == "nameserver 9.9.9.9\n"


def test_a_failed_copy_keeps_the_own_file(session, file, fake_runner, capsys):
    file.write_text(OWN)
    fake_runner.failures.add("cp")
    session.copy_resolv_conf()
    session.destructor()
    assert file.read_text() == OWN
    assert "was not copied" in capsys.readouterr().out


def test_a_disk_that_cannot_be_written_any_more_is_closed_all_the_same(
    session, file, fake_runner, monkeypatch, capsys
):
    file.write_text(OWN)
    session.copy_resolv_conf()

    def full(*_paths, **_options):
        raise OSError("No space left on device")

    monkeypatch.setattr(resolver.shutil, "copy2", full)
    session.destructor()
    assert "The image keeps the name servers of this machine" in capsys.readouterr().out
    assert file.read_text() == OF_THE_BUILDER
    assert fake_runner.find("rmdir", str(session.root_mount_path)) != []
