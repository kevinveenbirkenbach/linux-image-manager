import signal

import pytest

from lim.core import runner
from lim.core.errors import LimError
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.update import backup, register, running
from lim.image.initramfs.update.options import BootUpdateMode
from tests.unit.image.initramfs.boot_update_image import (
    KEPT_ONION,
    NEW_KEY,
    OLD_KEY,
    handlers_at,
    make_options,
    new_key_file,
)
from tests.unit.image.initramfs.remote.fakes import (
    FULL_LISTING,
    LOCAL_MODE,
    RECEIVED_KEY,
    SYSTEM_KEY,
    rebuilds_images,
    renumber,
    running_root,
)


@pytest.fixture
def target(tmp_path, fake_runner, monkeypatch):
    backend, root = running_root(tmp_path)
    rebuilds_images(monkeypatch)
    fake_runner.outputs["lsinitramfs"] = FULL_LISTING
    fake_runner.outputs["dropbearkey"] = "ssh-ed25519 AAAAdropbear root@pi\n"
    return backend, root, tmp_path / "backups"


class TestBootDir:
    def test_firmware_folder_with_config_txt_is_the_boot_dir(self, tmp_path):
        (tmp_path / "boot/firmware").mkdir(parents=True)
        (tmp_path / "boot/firmware/config.txt").write_text("")
        assert running.boot_dir(tmp_path) == tmp_path / "boot/firmware"

    def test_boot_is_the_boot_dir_without_firmware_config(self, tmp_path):
        (tmp_path / "boot/firmware").mkdir(parents=True)
        assert running.boot_dir(tmp_path) == tmp_path / "boot"


class TestUpdateRunningSystem:
    def test_backup_keeps_the_state_before_the_first_write(self, target, tmp_path):
        backend, root, backups = target
        options = make_options(authorized_keys=(new_key_file(tmp_path),))
        running.update_running_system(options, root, backups)
        (stamp,) = backups.iterdir()
        assert stamp.stat().st_mode & 0o777 == 0o700
        saved_keys = stamp / "root/etc/dropbear/initramfs/authorized_keys"
        assert saved_keys.read_text() == f"{OLD_KEY}\n"
        assert (stamp / "boot/initramfs8").read_bytes() == b"old initramfs"
        assert (stamp / "root/boot/initrd.img-6.6-v8").read_bytes() == b"old initrd"
        live = backend.authorized_keys_path(root).read_text()
        assert live == f"{OLD_KEY}\n{NEW_KEY}\n"

    def test_steps_of_the_offline_update_run_on_the_running_root(self, target, fake_runner):
        _backend, root, backups = target
        result = running.update_running_system(make_options(), root, backups)
        assert fake_runner.find("chroot", str(root), "update-initramfs", "-u")
        assert result.onion == KEPT_ONION
        assert result.host_keys == ["ssh-ed25519 AAAAdropbear root@pi"]
        assert result.system_host_keys == [SYSTEM_KEY]

    def test_skipped_rebuild_restores_the_backup_and_fails(self, target, tmp_path, monkeypatch):
        backend, root, backups = target
        monkeypatch.setattr(InitramfsToolsBackend, "rebuild_initramfs", lambda _self, _root: None)
        options = make_options(
            replace_authorized_keys=True, authorized_keys=(new_key_file(tmp_path),)
        )
        with pytest.raises(LimError, match="untouched"):
            running.update_running_system(options, root, backups)
        assert backend.authorized_keys_path(root).read_text() == f"{OLD_KEY}\n"

    def test_an_image_with_only_a_new_inode_number_counts_as_untouched(self, target, monkeypatch):
        _backend, root, backups = target

        def renumber_only(self, root):
            for image in self.initramfs_images(root, running.boot_dir(root)):
                renumber(image)

        monkeypatch.setattr(InitramfsToolsBackend, "rebuild_initramfs", renumber_only)
        with pytest.raises(LimError, match="untouched"):
            running.update_running_system(make_options(), root, backups)


ROTATE_BOTH = {"rotate_host_keys": True, "rotate_system_host_keys": True}


def _restarts(fake_runner):
    return [
        command for command in fake_runner.commands() if command[:2] == ["systemctl", "restart"]
    ]


class TestSshdRestart:
    @pytest.mark.parametrize("unit", running.SSHD_UNITS)
    def test_rotation_restarts_the_found_sshd_unit_after_the_rebuild(
        self, target, fake_runner, unit
    ):
        _backend, root, backups = target
        fake_runner.success_by_fragment[f"systemctl cat -- {unit}"] = True
        running.update_running_system(make_options(**ROTATE_BOTH), root, backups)
        assert _restarts(fake_runner) == [["systemctl", "restart", unit]]
        commands = fake_runner.commands()
        rebuild = commands.index(fake_runner.find("update-initramfs", "-u")[-1])
        assert commands.index(["systemctl", "restart", unit]) > rebuild

    def test_sshd_config_is_tested_right_before_the_restart(self, target, fake_runner):
        _backend, root, backups = target
        fake_runner.success_by_fragment["systemctl cat -- ssh.service"] = True
        running.update_running_system(make_options(**ROTATE_BOTH), root, backups)
        commands = fake_runner.commands()
        restart = commands.index(["systemctl", "restart", "ssh.service"])
        assert commands[restart - 1] == ["sshd", "-t"]

    def test_rejected_sshd_config_keeps_sshd_running_and_restores(self, target, fake_runner):
        _backend, root, backups = target
        fake_runner.success_by_fragment["systemctl cat -- ssh.service"] = True
        fake_runner.failures.add("sshd -t")
        with pytest.raises(LimError, match="sshd -t rejects"):
            running.update_running_system(make_options(**ROTATE_BOTH), root, backups)
        assert _restarts(fake_runner) == []
        assert (root / "boot/initrd.img-6.6-v8").read_bytes() == b"old initrd"

    @pytest.mark.parametrize(
        ("serves", "state"), [(True, "serves the restored"), (False, "start it on the console")]
    )
    def test_failed_restart_restores_and_restarts_sshd_again(
        self, target, fake_runner, serves, state
    ):
        _backend, root, backups = target
        fake_runner.success_by_fragment["systemctl cat -- ssh.service"] = True
        fake_runner.success_by_fragment["systemctl restart"] = serves
        fake_runner.failures.add("systemctl restart")
        with pytest.raises(LimError, match=state):
            running.update_running_system(make_options(**ROTATE_BOTH), root, backups)
        assert (root / "boot/initrd.img-6.6-v8").read_bytes() == b"old initrd"
        assert len(_restarts(fake_runner)) == 2

    def test_a_failed_restore_never_counts_as_restored_host_keys(
        self, target, fake_runner, monkeypatch
    ):
        _backend, root, backups = target
        fake_runner.success_by_fragment["systemctl"] = True
        fake_runner.failures.add("systemctl restart")

        def full_disk(*_args):
            raise OSError("No space left on device")

        monkeypatch.setattr(backup, "restore", full_disk)
        with pytest.raises(LimError, match="serves the host keys that are on the disk now"):
            running.update_running_system(make_options(**ROTATE_BOTH), root, backups)

    def test_no_stop_signal_reaches_a_restart(self, target, fake_runner, monkeypatch):
        _backend, root, backups = target
        fake_runner.success_by_fragment["systemctl cat -- ssh.service"] = True
        fake_runner.failures.add("systemctl restart")
        rotated = handlers_at(monkeypatch, runner, "run", "restart")
        restored = handlers_at(monkeypatch, runner, "succeeds", "restart")
        with pytest.raises(LimError, match="start it on the console"):
            running.update_running_system(make_options(**ROTATE_BOTH), root, backups)
        assert rotated == restored == [{signal.SIG_IGN}]

    def test_no_system_key_rotation_restarts_nothing(self, target, fake_runner):
        _backend, root, backups = target
        fake_runner.success_by_fragment["systemctl cat"] = True
        running.update_running_system(make_options(rotate_host_keys=True), root, backups)
        assert _restarts(fake_runner) == []

    def test_missing_sshd_unit_fails_naming_both_before_any_write(self, target, fake_runner):
        _backend, root, backups = target
        with pytest.raises(LimError, match=r"ssh\.service nor sshd\.service"):
            running.update_running_system(make_options(**ROTATE_BOTH), root, backups)
        assert not backups.exists()
        assert fake_runner.find("update-initramfs") == []


@pytest.fixture
def running_target(target, monkeypatch):
    _backend, root, backups = target
    monkeypatch.setattr(running, "ROOT", root)
    monkeypatch.setattr(running, "BACKUP_PARENT", backups)
    return target


def _answer(capsys):
    output = capsys.readouterr().out
    assert RECEIVED_KEY not in output
    return register.answered(output, RECEIVED_KEY)


@pytest.mark.usefixtures("received_key")
class TestCheck:
    def test_outdated_check_writes_nothing_and_exits_non_zero(self, running_target, capsys):
        backend, root, backups = running_target
        backend.tor_files(root)[0][1].write_text("old hook\n")
        with pytest.raises(SystemExit) as excinfo:
            running.run_running_system(make_options(check=True), LOCAL_MODE)
        assert excinfo.value.code == 1
        assert register.check_current_from(_answer(capsys)) is False
        assert not backups.exists()

    def test_current_check_writes_nothing_and_says_so(self, running_target, capsys):
        _backend, _root, backups = running_target
        running.run_running_system(make_options(check=True), LOCAL_MODE)
        assert register.check_current_from(_answer(capsys)) is True
        assert not backups.exists()


class TestRunningSystemEntry:
    @pytest.mark.usefixtures("received_key", "running_target")
    def test_prints_its_sealed_result_and_never_the_key(self, capsys):
        running.run_running_system(make_options(), LOCAL_MODE)
        assert _answer(capsys)["onion"] == KEPT_ONION

    @pytest.mark.parametrize("check", [True, False])
    def test_without_the_key_of_a_remote_run_nothing_starts(
        self, running_target, tmp_path, monkeypatch, check
    ):
        _backend, _root, backups = running_target
        monkeypatch.setattr(register, "KEY_FILE", tmp_path / "missing")
        with pytest.raises(LimError, match="the package that --remote sends"):
            running.run_running_system(make_options(check=check), LOCAL_MODE)
        assert not backups.exists()

    @pytest.mark.parametrize(
        ("options", "mode"),
        [
            (make_options(add_tor_unlock=True, unlock_target="pi"), LOCAL_MODE),
            (
                make_options(),
                BootUpdateMode(remote="pi", address=None, remote_user=None, running_system=True),
            ),
        ],
    )
    def test_host_side_flags_are_refused(self, monkeypatch, options, mode):
        monkeypatch.setattr(running, "update_running_system", lambda *_a: pytest.fail("ran"))
        with pytest.raises(LimError, match="--running-system takes no"):
            running.run_running_system(options, mode)
