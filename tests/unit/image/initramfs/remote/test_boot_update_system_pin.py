import json
import os
import pwd

import pytest

from lim.core import device as device_module
from lim.core import system
from lim.core.device import Device
from lim.core.errors import LimError
from lim.image import wizard
from lim.image.initramfs.update import run as boot_update
from lim.image.plan import ImagePlan
from lim.image.security import hostkeys, unlock
from lim.image.session import ImageSession
from tests.unit.image.initramfs.boot_update_image import (
    DISK_UUID,
    KEPT_ONION,
    digest,
    make_options,
    new_key_file,
    recorded_image,
)
from tests.unit.image.initramfs.remote.fakes import SYSTEM_KEY


def _pins(home):
    known_hosts = hostkeys.known_hosts_path(home)
    return dict(line.split(" ", 1) for line in known_hosts.read_text().splitlines())


class TestOfflinePin:
    @pytest.mark.usefixtures("fake_runner")
    def test_recording_run_pins_the_image_sshd_keys_as_the_system_alias(self, tmp_path, home):
        backend, session = recorded_image(tmp_path, home, "/k")
        ssh = session.root_mount_path / "etc/ssh"
        (ssh / "ssh_host_ed25519_key.pub").write_text(f"{SYSTEM_KEY}\n")
        (ssh / "ssh_host_rsa_key.pub").write_text("ssh-rsa AAAArsa root@pi\n")
        boot_update.update_image(make_options(add_tor_unlock=True), session, backend)
        pinned = hostkeys.known_hosts_path(home).read_text().splitlines()
        alias = hostkeys.system_host_key_alias("pi")
        assert [line for line in pinned if line.startswith(f"{alias} ")] == [
            f"{alias} ssh-ed25519 AAAAsystem",
            f"{alias} ssh-rsa AAAArsa",
        ]

    @pytest.mark.usefixtures("fake_runner")
    def test_image_without_sshd_keys_leaves_the_system_alias_unpinned(self, tmp_path, home):
        backend, session = recorded_image(tmp_path, home, "/k")
        boot_update.update_image(make_options(add_tor_unlock=True), session, backend)
        known_hosts = hostkeys.known_hosts_path(home)
        assert not hostkeys.is_pinned(known_hosts, hostkeys.system_host_key_alias("pi"))

    @pytest.mark.usefixtures("fake_runner")
    def test_symlinked_sshd_key_is_refused_as_a_failed_pin(self, tmp_path, home):
        backend, session = recorded_image(tmp_path, home, "/k")
        outside = tmp_path / "host.pub"
        outside.write_text("ssh-ed25519 AAAAhost me@laptop\n")
        (session.root_mount_path / "etc/ssh/ssh_host_ed25519_key.pub").symlink_to(outside)
        with pytest.raises(LimError, match="host key pin failed"):
            boot_update.update_image(make_options(add_tor_unlock=True), session, backend)


def _tree_digest(path):
    return {str(entry): digest(entry) for entry in sorted(path.rglob("*")) if entry.is_file()}


def _plug(monkeypatch, fake_runner, image):
    def mount_folders(session):
        session.root_mount_path = image.root_mount_path
        session.boot_mount_path = image.boot_mount_path

    monkeypatch.setattr(system, "is_root", lambda: True)
    monkeypatch.setattr(device_module, "select_unmounted_device", lambda: Device("sda"))
    monkeypatch.setattr(ImageSession, "make_working_folder", lambda _self: None)
    monkeypatch.setattr(ImageSession, "make_mount_folders", mount_folders)
    fake_runner.outputs["dumpe2fs"] = "Filesystem features:      has_journal extent"
    fake_runner.outputs["mapper"] = "ext4"
    fake_runner.outputs["/dev/sda1 -s TYPE"] = "vfat"
    fake_runner.outputs["TYPE"] = "crypto_LUKS"
    fake_runner.outputs["UUID"] = DISK_UUID


class TestUnlockTargetAlone:
    def test_pins_the_system_alias_and_changes_no_boot_file(
        self, tmp_path, home, monkeypatch, fake_runner
    ):
        _backend, image = recorded_image(tmp_path, home, "/k")
        key = image.root_mount_path / "etc/ssh/ssh_host_ed25519_key.pub"
        key.write_text(f"{SYSTEM_KEY}\n")
        _plug(monkeypatch, fake_runner, image)
        before = {**_tree_digest(image.root_mount_path), **_tree_digest(image.boot_mount_path)}
        boot_update.run_boot_update(make_options(unlock_target="pi"))
        after = {**_tree_digest(image.root_mount_path), **_tree_digest(image.boot_mount_path)}
        assert after == before
        assert fake_runner.find("update-initramfs") == []
        assert fake_runner.find("cryptsetup", "--readonly", "luksOpen")
        assert _pins(home)[hostkeys.system_host_key_alias("pi")] == "ssh-ed25519 AAAAsystem"
        record = json.loads((unlock.records_dir(home) / "pi.json").read_text())
        assert record["luks_uuid"] == DISK_UUID
        assert record["target"] == KEPT_ONION

    def test_with_a_key_but_no_recording_flag_is_refused(self, tmp_path, monkeypatch):
        monkeypatch.setattr(device_module, "select_unmounted_device", lambda: pytest.fail("dev"))
        options = make_options(unlock_target="pi", authorized_keys=(new_key_file(tmp_path),))
        with pytest.raises(LimError, match="--unlock-target alone"):
            boot_update.run_boot_update(options)


@pytest.mark.usefixtures("fake_runner")
def test_refresh_pins_the_system_alias_of_the_record_bound_by_luks_uuid(tmp_path, home):
    backend, session = recorded_image(tmp_path, home, "/k")
    saved = {"target": KEPT_ONION, "key": "/k", "luks_uuid": DISK_UUID}
    unlock.save_record(home, os.getuid(), os.getgid(), "box", saved)
    (session.root_mount_path / "etc/ssh/ssh_host_ed25519_key.pub").write_text(f"{SYSTEM_KEY}\n")
    boot_update.update_image(make_options(), session, backend)
    assert hostkeys.system_host_key_alias("box") in _pins(home)
    assert hostkeys.system_host_key_alias("pi") not in _pins(home)


def test_image_build_pins_the_system_alias_next_to_the_initramfs_alias(tmp_path, monkeypatch):
    owner = pwd.struct_passwd(("op", "x", os.getuid(), os.getgid(), "", str(tmp_path), "/bin/sh"))
    monkeypatch.setattr(wizard.pwd, "getpwnam", lambda _name: owner)
    session = ImageSession(Device("sda"))
    session.root_mount_path = tmp_path / "root"
    session.root_partition_uuid = "uuid-a"
    (session.root_mount_path / "etc/ssh").mkdir(parents=True)
    (session.root_mount_path / "etc/ssh/ssh_host_ecdsa_key.pub").write_text(SYSTEM_KEY + "\n")
    answers = wizard._Answers("op", None, tmp_path / "id.pub", "pi", "pi", "", replace_record=False)
    assert wizard._save_unlock_record(ImagePlan(distribution="arch"), answers, session, "pi", "x")
    pins = _pins(tmp_path)
    assert pins[hostkeys.host_key_alias("pi")] == "ssh-ed25519 AAAAsystem"
    assert pins[hostkeys.system_host_key_alias("pi")] == "ssh-ed25519 AAAAsystem"
