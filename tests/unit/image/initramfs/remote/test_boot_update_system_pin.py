import json
import os
import pwd
import re

import pytest

from lim.core import device as device_module
from lim.core import runner, system
from lim.core.device import Device
from lim.core.errors import LimError
from lim.image import wizard
from lim.image.initramfs.initramfs_tools import (
    INITRAMFS_CONF_PATH,
    REGENERATE_HOST_KEYS_UNIT,
    InitramfsToolsBackend,
)
from lim.image.initramfs.update import run as boot_update
from lim.image.plan import ImagePlan
from lim.image.security import hostkeys, unlock
from lim.image.security.tang.options import NO_TANG
from lim.image.session import ImageSession
from tests.unit.image.initramfs._boot_update_image import (
    DISK_UUID,
    KEPT_ONION,
    build_image,
    digest,
    make_options,
    new_key_file,
    recorded_image,
)
from tests.unit.image.initramfs.remote._fakes import (
    SYSTEM_KEY,
    TrustLockHolds,
    pin_system,
)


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
        boot_update.update_image(make_options(add_tor_unlock=True), session, backend, NO_TANG)
        pinned = hostkeys.known_hosts_path(home).read_text().splitlines()
        alias = hostkeys.system_host_key_alias("pi")
        assert [line for line in pinned if line.startswith(f"{alias} ")] == [
            f"{alias} ssh-ed25519 AAAAsystem",
            f"{alias} ssh-rsa AAAArsa",
        ]

    @pytest.mark.usefixtures("fake_runner")
    def test_record_and_system_pin_are_written_in_one_lock_hold(self, tmp_path, home, monkeypatch):
        backend, session = recorded_image(tmp_path, home, "/k")
        (session.root_mount_path / "etc/ssh/ssh_host_ed25519_key.pub").write_text(f"{SYSTEM_KEY}\n")
        holds = TrustLockHolds(monkeypatch)
        boot_update.update_image(make_options(add_tor_unlock=True), session, backend, NO_TANG)
        assert holds.seen["record"] is not None
        assert holds.seen[hostkeys.system_host_key_alias("pi")] == holds.seen["record"]

    @pytest.mark.usefixtures("fake_runner")
    def test_image_without_sshd_keys_leaves_the_system_alias_unpinned(self, tmp_path, home):
        backend, session = recorded_image(tmp_path, home, "/k")
        boot_update.update_image(make_options(add_tor_unlock=True), session, backend, NO_TANG)
        known_hosts = hostkeys.known_hosts_path(home)
        assert not hostkeys.is_pinned(known_hosts, hostkeys.system_host_key_alias("pi"))

    @pytest.mark.usefixtures("fake_runner")
    def test_symlinked_sshd_key_is_refused_as_a_failed_pin(self, tmp_path, home):
        backend, session = recorded_image(tmp_path, home, "/k")
        outside = tmp_path / "host.pub"
        outside.write_text("ssh-ed25519 AAAAhost me@laptop\n")
        (session.root_mount_path / "etc/ssh/ssh_host_ed25519_key.pub").symlink_to(outside)
        with pytest.raises(LimError, match="host key pin failed"):
            boot_update.update_image(make_options(add_tor_unlock=True), session, backend, NO_TANG)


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
    @pytest.mark.usefixtures("no_plan")
    def test_pins_the_system_alias_and_changes_no_boot_file(
        self, tmp_path, home, monkeypatch, fake_runner
    ):
        _backend, image = recorded_image(tmp_path, home, "/k")
        key = image.root_mount_path / "etc/ssh/ssh_host_ed25519_key.pub"
        key.write_text(f"{SYSTEM_KEY}\n")
        _plug(monkeypatch, fake_runner, image)
        pin_system(home, "PI")
        before = {**_tree_digest(image.root_mount_path), **_tree_digest(image.boot_mount_path)}
        boot_update.run_boot_update(make_options(unlock_target="pi"), NO_TANG)
        after = {**_tree_digest(image.root_mount_path), **_tree_digest(image.boot_mount_path)}
        assert after == before
        assert hostkeys.system_host_key_alias("PI") not in _pins(home)
        assert fake_runner.find("update-initramfs") == []
        assert fake_runner.find("cryptsetup", "--readonly", "luksOpen")
        assert _pins(home)[hostkeys.system_host_key_alias("pi")] == "ssh-ed25519 AAAAsystem"
        record = json.loads((unlock.records_dir(home) / "pi.json").read_text())
        assert record["luks_uuid"] == DISK_UUID
        assert record["target"] == KEPT_ONION

    def test_without_sshd_keys_is_refused_and_pins_nothing(
        self, tmp_path, home, monkeypatch, fake_runner
    ):
        _backend, image = recorded_image(tmp_path, home, "/k")
        _plug(monkeypatch, fake_runner, image)
        with pytest.raises(LimError, match="No sshd host key"):
            boot_update.run_boot_update(make_options(unlock_target="pi"), NO_TANG)
        known_hosts = hostkeys.known_hosts_path(home)
        assert not hostkeys.is_pinned(known_hosts, hostkeys.system_host_key_alias("pi"))
        assert "luks_uuid" not in json.loads((unlock.records_dir(home) / "pi.json").read_text())

    def test_a_name_without_a_record_is_refused_and_creates_none(
        self, tmp_path, home, monkeypatch, fake_runner
    ):
        image = build_image(tmp_path, InitramfsToolsBackend())
        (image.root_mount_path / "etc/ssh/ssh_host_ed25519_key.pub").write_text(f"{SYSTEM_KEY}\n")
        _plug(monkeypatch, fake_runner, image)
        with pytest.raises(LimError, match="No readable unlock record is named pi"):
            boot_update.run_boot_update(make_options(unlock_target="pi"), NO_TANG)
        assert not unlock.records_dir(home).exists()

    def test_with_a_key_but_no_recording_flag_is_refused(self, tmp_path, monkeypatch):
        monkeypatch.setattr(device_module, "select_unmounted_device", lambda: pytest.fail("dev"))
        options = make_options(unlock_target="pi", authorized_keys=(new_key_file(tmp_path),))
        with pytest.raises(LimError, match="--unlock-target alone"):
            boot_update.run_boot_update(options, NO_TANG)


@pytest.mark.usefixtures("fake_runner")
def test_refresh_pins_the_system_alias_of_the_record_bound_by_luks_uuid(tmp_path, home):
    backend, session = recorded_image(tmp_path, home, "/k")
    unlock.save_record(home, os.getuid(), os.getgid(), "box", {"luks_uuid": DISK_UUID})
    (session.root_mount_path / "etc/ssh/ssh_host_ed25519_key.pub").write_text(f"{SYSTEM_KEY}\n")
    boot_update.update_image(make_options(), session, backend, NO_TANG)
    assert hostkeys.system_host_key_alias("box") in _pins(home)
    assert hostkeys.system_host_key_alias("pi") not in _pins(home)


PIN_RUN = "lim --type boot-update --unlock-target NAME"


@pytest.mark.usefixtures("fake_runner")
@pytest.mark.parametrize(("disks", "named"), [([""], "pi"), ([DISK_UUID, DISK_UUID], "box, pi")])
def test_a_refresh_that_cannot_tell_the_record_says_what_to_run_and_pins_none(
    tmp_path, home, capfd, disks, named
):
    backend, session = recorded_image(tmp_path, home, "/k")
    for name, disk in zip(("pi", "box"), disks, strict=False):
        record = {"target": KEPT_ONION, "key": "/k", "luks_uuid": disk}
        unlock.save_record(home, os.getuid(), os.getgid(), name, record)
    (session.root_mount_path / "etc/ssh/ssh_host_ed25519_key.pub").write_text(f"{SYSTEM_KEY}\n")
    boot_update.update_image(make_options(), session, backend, NO_TANG)
    said = [line for line in capfd.readouterr().out.splitlines() if PIN_RUN in line]
    assert len(said) == 1
    assert f"unlock records {named}, if any," in said[0]
    assert not hostkeys.known_hosts_path(home).exists()


@pytest.mark.usefixtures("fake_runner")
def test_a_refresh_names_no_record_of_another_disk_or_with_an_odd_name(tmp_path, home, capfd):
    backend, session = recorded_image(tmp_path, home, "/k")
    for name, disk in (("pi", "another-disk"), ("pi\x1b[2J", DISK_UUID)):
        unlock.save_record(home, os.getuid(), os.getgid(), name, {"luks_uuid": disk})
    boot_update.update_image(make_options(), session, backend, NO_TANG)
    assert re.search(f"{PIN_RUN}|\x1b\\[2J", capfd.readouterr().out) is None


def _image_root(tmp_path):
    root = tmp_path / "root"
    (root / "etc/ssh").mkdir(parents=True)
    return root


def _arch_root(tmp_path):
    (_image_root(tmp_path) / "etc/ssh/ssh_host_ecdsa_key.pub").write_text(SYSTEM_KEY + "\n")


def _save_built_record(tmp_path, monkeypatch, distribution):
    owner = pwd.struct_passwd(("op", "x", os.getuid(), os.getgid(), "", str(tmp_path), "/bin/sh"))
    monkeypatch.setattr(wizard.pwd, "getpwnam", lambda _name: owner)
    session = ImageSession(Device("sda"))
    session.root_mount_path = tmp_path / "root"
    session.root_partition_uuid = "uuid-a"
    answers = wizard._Answers(
        "op", None, tmp_path / "id.pub", "pi", "pi", "", "", replace_record=False
    )
    plan = ImagePlan(distribution=distribution)
    return wizard._save_unlock_record(plan, answers, session, "pi", "x")


def test_image_build_pins_the_system_alias_next_to_the_initramfs_alias(tmp_path, monkeypatch):
    _arch_root(tmp_path)
    assert _save_built_record(tmp_path, monkeypatch, "arch")
    pins = _pins(tmp_path)
    assert pins[hostkeys.host_key_alias("pi")] == "ssh-ed25519 AAAAsystem"
    assert pins[hostkeys.system_host_key_alias("pi")] == "ssh-ed25519 AAAAsystem"


def test_debian_build_generates_keeps_and_pins_the_sshd_host_keys(
    tmp_path, monkeypatch, fake_runner
):
    root = _image_root(tmp_path)
    (root / INITRAMFS_CONF_PATH).parent.mkdir(parents=True)
    (root / INITRAMFS_CONF_PATH).write_text("MODULES=most\n")
    recorded = fake_runner.run

    def run(cmd, **options):
        if "ssh-keygen" in cmd:
            (root / "etc/ssh/ssh_host_ed25519_key.pub").write_text(f"{SYSTEM_KEY}\n")
        return recorded(cmd, **options)

    monkeypatch.setattr(runner, "run", run)
    InitramfsToolsBackend().configure_initramfs(ImagePlan(distribution="raspios"), root)
    assert _save_built_record(tmp_path, monkeypatch, "raspios")
    assert fake_runner.find("chroot", "systemctl", "mask", REGENERATE_HOST_KEYS_UNIT)
    assert _pins(tmp_path)[hostkeys.system_host_key_alias("pi")] == "ssh-ed25519 AAAAsystem"


def test_image_build_pins_the_system_alias_in_the_record_lock_hold(tmp_path, monkeypatch):
    holds = TrustLockHolds(monkeypatch)
    _arch_root(tmp_path)
    assert _save_built_record(tmp_path, monkeypatch, "arch")
    assert holds.seen["record"] is not None
    assert holds.seen[hostkeys.system_host_key_alias("pi")] == holds.seen["record"]
