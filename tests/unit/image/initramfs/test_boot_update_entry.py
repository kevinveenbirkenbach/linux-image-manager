import os
import signal
from dataclasses import replace

import pytest

from lim.core import device as device_module
from lim.core import runner, write_plan
from lim.core.errors import LimError
from lim.core.readonly import READ_ONLY_MOUNT_OPTIONS
from lim.image import crossarch
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.update import run as boot_update
from lim.image.security.tang.options import NO_TANG
from tests._keys import PUBLIC_KEY
from tests.unit.image.initramfs._boot_update_image import (
    WatchedImage,
    build_image,
    digest,
    ended_by,
    handlers_at,
    make_options,
    plugged_device,
    signal_before,
)


def _tree_digest(path):
    return {str(entry): digest(entry) for entry in sorted(path.rglob("*")) if entry.is_file()}


@pytest.fixture
def plugged(tmp_path, home, monkeypatch, fake_runner):
    image = WatchedImage(tmp_path, home, monkeypatch)

    def mount_folders(session):
        session.root_mount_path, session.boot_mount_path = image.root, image.boot

    plugged_device(monkeypatch, mount_folders)
    monkeypatch.setattr(crossarch, "image_architecture", lambda _root: "aarch64")
    monkeypatch.setattr(crossarch, "ensure_ready", lambda _architecture: None)
    fake_runner.outputs["TYPE"] = "crypto_LUKS"
    return image


@pytest.mark.usefixtures("planned", "quiet_signals")
class TestStopSignal:
    @staticmethod
    def _stopped_in_the_clean_up(monkeypatch, rebuild):
        monkeypatch.setattr(InitramfsToolsBackend, "rebuild_initramfs", rebuild)
        signal_before(monkeypatch, boot_update.ImageSession, "_umount", signal.SIGTERM)
        closed = handlers_at(monkeypatch, runner, "run", "luksClose")
        ended = ended_by(lambda: boot_update.run_boot_update(make_options(), NO_TANG))
        assert closed == [{signal.SIG_IGN}]
        return ended

    def test_a_termination_restores_the_image_and_a_second_one_still_closes_it(
        self, plugged, monkeypatch
    ):
        before = plugged.current(), plugged.stored()

        def rebuild(_backend, _root):
            (plugged.boot / "initramfs8").write_bytes(b"half written")
            os.kill(os.getpid(), signal.SIGTERM)

        assert self._stopped_in_the_clean_up(monkeypatch, rebuild) is KeyboardInterrupt
        assert (plugged.current(), plugged.stored()) == before

    def test_a_finished_update_is_closed_despite_a_termination(self, plugged, monkeypatch):
        def rebuild(_backend, root):
            plugged.backend.rebuild_initramfs(root)

        assert self._stopped_in_the_clean_up(monkeypatch, rebuild) is None
        assert plugged.stored() == plugged.current()

    @pytest.mark.parametrize("check", [True, False])
    def test_a_stop_right_before_the_clean_up_does_not_skip_it(
        self, plugged, monkeypatch, fake_runner, check
    ):
        def rebuild(_backend, root):
            plugged.backend.rebuild_initramfs(root)

        monkeypatch.setattr(InitramfsToolsBackend, "rebuild_initramfs", rebuild)
        monkeypatch.setattr(boot_update, "_check", lambda *_args: None)
        signal_before(monkeypatch, boot_update.ImageSession, "destructor", signal.SIGTERM)
        options = make_options(check=check)
        assert ended_by(lambda: boot_update.run_boot_update(options, NO_TANG)) is None
        assert fake_runner.find("rmdir")


class TestRunBootUpdate:
    def test_replace_without_keys_is_refused_before_any_device(self, monkeypatch):
        monkeypatch.setattr(device_module, "select_unmounted_device", lambda: pytest.fail("device"))
        with pytest.raises(LimError, match="needs at least one"):
            boot_update.run_boot_update(make_options(replace_authorized_keys=True), NO_TANG)

    def test_a_key_path_that_ssh_would_rewrite_is_refused_before_any_device(
        self, monkeypatch, tmp_path
    ):
        monkeypatch.setattr(device_module, "select_unmounted_device", lambda: pytest.fail("device"))
        key = tmp_path / "${USER}.pub"
        key.write_text("ssh-ed25519 AAAA user@host\n")
        with pytest.raises(LimError, match="as a variable"):
            boot_update.run_boot_update(make_options(authorized_keys=(key,)), NO_TANG)

    @pytest.mark.parametrize(
        "text", ["", f'from="10.0.0.1" {PUBLIC_KEY}', f'command="uptime" {PUBLIC_KEY}']
    )
    def test_a_key_that_could_not_unlock_is_refused_before_any_device(
        self, monkeypatch, tmp_path, text
    ):
        monkeypatch.setattr(device_module, "select_unmounted_device", lambda: pytest.fail("device"))
        good, wrong = tmp_path / "good.pub", tmp_path / "wrong.pub"
        good.write_text(PUBLIC_KEY)
        wrong.write_text(text)
        options = make_options(authorized_keys=(good, wrong), replace_authorized_keys=True)
        with pytest.raises(LimError, match=r"wrong\.pub holds no key that lim takes"):
            boot_update.run_boot_update(options, NO_TANG)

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
        plugged_device(monkeypatch, lambda _self: None)
        fake_runner.outputs["TYPE"] = "ext4"
        with pytest.raises(LimError, match="not a lim-encrypted image"):
            boot_update.run_boot_update(make_options(), NO_TANG)
        assert fake_runner.find("cryptsetup") == []

    def test_a_wrong_typed_name_stops_the_update_before_decrypting(
        self, monkeypatch, fake_runner, answers, capsys
    ):
        plugged_device(monkeypatch, lambda _self: None)
        fake_runner.outputs["TYPE"] = "crypto_LUKS"
        answers("sdb")
        with pytest.raises(LimError, match="typed name is not sda"):
            boot_update.run_boot_update(make_options(), NO_TANG)
        assert write_plan.REWRITES_BOOT in capsys.readouterr().out
        assert fake_runner.find("cryptsetup") == []

    @pytest.mark.usefixtures("no_plan")
    def test_check_reports_and_writes_nothing(self, monkeypatch, fake_runner, tmp_path, capsys):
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
        plugged_device(monkeypatch, mount_folders)
        monkeypatch.setattr(crossarch, "ensure_ready", architectures.append)
        fake_runner.outputs["dumpe2fs"] = "Filesystem features:      has_journal extent"
        fake_runner.outputs["mapper"] = "ext4"
        fake_runner.outputs["/dev/sda1 -s TYPE"] = "vfat"
        fake_runner.outputs["TYPE"] = "crypto_LUKS"
        before = _tree_digest(tmp_path)
        with pytest.raises(SystemExit) as excinfo:
            boot_update.run_boot_update(make_options(check=True), NO_TANG)
        assert excinfo.value.code == 1
        assert "/dev/sda needs" in capsys.readouterr().out
        assert architectures == []
        assert len(fake_runner.find("cryptsetup", "--readonly", "luksOpen")) == 1
        mounts = [command[1:3] for command in fake_runner.commands() if command[0] == "mount"]
        assert mounts == [
            ["-o", READ_ONLY_MOUNT_OPTIONS["vfat"]],
            ["-o", READ_ONLY_MOUNT_OPTIONS["ext4"]],
        ]
        assert _tree_digest(tmp_path) == before
