from dataclasses import replace

import pytest

from lim.core import device as device_module
from lim.core import system, write_plan
from lim.core.device import Device
from lim.core.errors import LimError
from lim.core.readonly import READ_ONLY_MOUNT_OPTIONS
from lim.image import crossarch
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.update import run as boot_update
from lim.image.security.tang.options import NO_TANG
from tests.unit.image.initramfs.boot_update_image import (
    build_image,
    digest,
    make_options,
)


def _tree_digest(path):
    return {str(entry): digest(entry) for entry in sorted(path.rglob("*")) if entry.is_file()}


def _plugged_device(monkeypatch, mount_folders):
    monkeypatch.setattr(system, "is_root", lambda: True)
    monkeypatch.setattr(device_module, "select_unmounted_device", lambda: Device("sda"))
    monkeypatch.setattr(boot_update.ImageSession, "make_working_folder", lambda _self: None)
    monkeypatch.setattr(boot_update.ImageSession, "make_mount_folders", mount_folders)


class TestRunBootUpdate:
    def test_replace_without_keys_is_refused_before_any_device(self, monkeypatch):
        monkeypatch.setattr(device_module, "select_unmounted_device", lambda: pytest.fail("device"))
        with pytest.raises(LimError, match="needs at least one"):
            boot_update.run_boot_update(make_options(replace_authorized_keys=True), NO_TANG)

    @pytest.mark.parametrize(
        "flags",
        [{"rotate_system_host_keys": True}],
    )
    def test_dependent_flag_alone_is_refused_before_any_device(self, monkeypatch, flags):
        monkeypatch.setattr(device_module, "select_unmounted_device", lambda: pytest.fail("device"))
        with pytest.raises(LimError, match="needs"):
            boot_update.run_boot_update(make_options(**flags), NO_TANG)

    @pytest.mark.parametrize(
        "tang",
        [replace(NO_TANG, remove=True), replace(NO_TANG, url="http://10.20.0.200")],
    )
    def test_tang_options_are_refused_on_a_pins_only_run(self, monkeypatch, tang):
        monkeypatch.setattr(device_module, "select_unmounted_device", lambda: pytest.fail("device"))
        with pytest.raises(LimError, match="the Tang options need a recording flag"):
            boot_update.run_boot_update(make_options(unlock_target="pi"), tang)

    @pytest.mark.usefixtures("no_plan")
    def test_non_luks_root_is_refused_before_decrypting(self, monkeypatch, fake_runner):
        _plugged_device(monkeypatch, lambda _self: None)
        fake_runner.outputs["TYPE"] = "ext4"
        with pytest.raises(LimError, match="not a lim-encrypted image"):
            boot_update.run_boot_update(make_options(), NO_TANG)
        assert fake_runner.find("cryptsetup") == []

    def test_a_wrong_typed_name_stops_the_update_before_decrypting(
        self, monkeypatch, fake_runner, answers, capsys
    ):
        _plugged_device(monkeypatch, lambda _self: None)
        fake_runner.outputs["TYPE"] = "crypto_LUKS"
        answers("sdb")
        with pytest.raises(LimError, match="Typed name did not match sda"):
            boot_update.run_boot_update(make_options(), NO_TANG)
        assert write_plan.REWRITES_BOOT in capsys.readouterr().out
        assert fake_runner.find("cryptsetup") == []

    @pytest.mark.usefixtures("no_plan")
    def test_check_reports_and_writes_nothing(self, monkeypatch, fake_runner, tmp_path):
        backend = InitramfsToolsBackend()
        image = build_image(tmp_path, backend)
        (image.root_mount_path / "usr/bin").mkdir(parents=True)
        (image.root_mount_path / "usr/bin/env").write_bytes(
            b"\x7fELF" + bytes([2, 1]) + bytes(12) + (183).to_bytes(2, "little") + bytes(44)
        )
        backend.tor_files(image.root_mount_path)[0][1].write_text("old hook\n")

        def mount_folders(session):
            session.root_mount_path = image.root_mount_path
            session.boot_mount_path = image.boot_mount_path

        architectures = []
        _plugged_device(monkeypatch, mount_folders)
        monkeypatch.setattr(crossarch, "ensure_ready", architectures.append)
        fake_runner.outputs["dumpe2fs"] = "Filesystem features:      has_journal extent"
        fake_runner.outputs["mapper"] = "ext4"
        fake_runner.outputs["/dev/sda1 -s TYPE"] = "vfat"
        fake_runner.outputs["TYPE"] = "crypto_LUKS"
        before = _tree_digest(tmp_path)
        with pytest.raises(SystemExit) as excinfo:
            boot_update.run_boot_update(make_options(check=True), NO_TANG)
        assert excinfo.value.code == 1
        assert architectures == []
        assert len(fake_runner.find("cryptsetup", "--readonly", "luksOpen")) == 1
        mounts = [command[2:4] for command in fake_runner.commands() if command[0] == "mount"]
        assert mounts == [
            ["-o", READ_ONLY_MOUNT_OPTIONS["vfat"]],
            ["-o", READ_ONLY_MOUNT_OPTIONS["ext4"]],
        ]
        assert _tree_digest(tmp_path) == before
