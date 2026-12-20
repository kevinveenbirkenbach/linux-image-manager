import configparser
import io
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from lim.core.errors import LimError
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.security import package_hooks
from lim.image.security.tamper import entry, settings, transaction
from lim.image.security.tang import hashes

FSTAB = "/dev/mapper/root / ext4 defaults 0 1\n/dev/mmcblk0p1 {point} vfat defaults 0 2\n"


def _root(tmp_path, point):
    root = tmp_path / "root"
    (root / "etc").mkdir(parents=True)
    (root / "etc/fstab").write_text(FSTAB.format(point=point))
    return root


@pytest.mark.usefixtures("local_install")
class TestInstall:
    @pytest.mark.parametrize(
        ("backend", "manager", "point"),
        [
            (InitramfsToolsBackend(), "apt", "/boot/firmware"),
            (MkinitcpioBackend(), "pacman", "/boot"),
        ],
    )
    def test_settings_name_the_boot_mount_and_the_package_manager(
        self, tmp_path, backend, manager, point
    ):
        root = _root(tmp_path, point)
        package_hooks.install(backend, root)
        assert settings.load(root) == settings.Settings(Path(point), manager)

    def test_apt_hooks_run_the_shipped_entry(self, tmp_path):
        root = _root(tmp_path, "/boot/firmware")
        package_hooks.install(InitramfsToolsBackend(), root)
        config = (root / "etc/apt/apt.conf.d/80lim-tamper").read_text()
        commands = [line.split('"')[1].split() for line in config.splitlines()]
        assert sorted(argv[-1] for argv in commands) == ["post", "pre"]
        assert all((root / argv[-2].lstrip("/")).is_file() for argv in commands)

    def test_pacman_hooks_check_before_and_take_over_after(self, tmp_path):
        root = _root(tmp_path, "/boot")
        package_hooks.install(MkinitcpioBackend(), root)
        hooks = {
            path.name: dict(
                line.split(" = ", 1) for line in path.read_text().splitlines() if " = " in line
            )
            for path in (root / "etc/pacman.d/hooks").iterdir()
        }
        when = {values["When"]: values["Exec"].split() for values in hooks.values()}
        assert {name: argv[-1] for name, argv in when.items()} == {
            "PreTransaction": "pre",
            "PostTransaction": "post",
        }
        assert all((root / argv[-2].lstrip("/")).is_file() for argv in when.values())

    def test_pacman_runs_the_check_before_and_the_take_over_after_mkinitcpio(self, tmp_path):
        root = _root(tmp_path, "/boot")
        package_hooks.install(MkinitcpioBackend(), root)
        own = {
            path.read_text().split("When = ", 1)[1].split()[0]: path.name
            for path in (root / "etc/pacman.d/hooks").iterdir()
        }
        order = sorted([*own.values(), "60-mkinitcpio-remove.hook", "90-mkinitcpio-install.hook"])
        assert order[0] == own["PreTransaction"]
        assert order[-1] == own["PostTransaction"]

    def test_the_shipped_modules_import_without_the_installed_lim(self, tmp_path):
        root = _root(tmp_path, "/boot/firmware")
        package_hooks.install(InitramfsToolsBackend(), root)
        hook = root / package_hooks.MODULE_DIR / package_hooks.ENTRY
        started = subprocess.run(
            [sys.executable, "-E", "-s", "-S", str(hook), "--bogus"],
            capture_output=True,
            check=False,
            cwd=tmp_path,
        )
        assert started.returncode == 2, started.stderr.decode()

    @pytest.mark.parametrize("backend", [InitramfsToolsBackend(), MkinitcpioBackend()])
    def test_the_boot_unit_is_enabled_and_runs_the_boot_check(self, tmp_path, backend):
        root = _root(tmp_path, "/boot")
        package_hooks.install(backend, root)
        unit = root / package_hooks.UNIT_DIR / package_hooks.BOOT_UNIT
        wanted = root / package_hooks.WANTS_DIR / package_hooks.BOOT_UNIT
        assert stat.S_IMODE(unit.stat().st_mode) == 0o644
        assert wanted.is_symlink()
        assert wanted.resolve() == unit.resolve()
        parsed = configparser.ConfigParser()
        parsed.read_string(unit.read_text())
        argv = parsed["Service"]["ExecStart"].split()
        hook = root / argv[-2].lstrip("/")
        assert stat.S_IMODE(hook.stat().st_mode) == 0o755
        started = subprocess.run(
            [sys.executable, *argv[1:-2], str(hook), argv[-1]],
            capture_output=True,
            check=False,
            cwd=tmp_path,
        )
        assert started.returncode == 1, started.stderr.decode()
        assert "boot check failed" in started.stderr.decode()

    def test_an_image_without_a_vfat_boot_mount_is_refused(self, tmp_path):
        root = _root(tmp_path, "/boot/firmware")
        (root / "etc/fstab").write_text("/dev/mapper/root / ext4 defaults 0 1\n")
        with pytest.raises(LimError, match="0 vfat boot partitions"):
            package_hooks.install(InitramfsToolsBackend(), root)


def test_baseline_records_every_boot_file(tmp_path):
    boot = tmp_path / "boot"
    (boot / "overlays").mkdir(parents=True)
    (boot / "cmdline.txt").write_text("root=/dev/mapper/root\n")
    (boot / "overlays/x.dtbo").write_bytes(b"dtbo")
    package_hooks.baseline(tmp_path / "root", boot)
    stored = hashes.read(tmp_path / "root/etc/lim/boot-files.sha256")
    assert stored == hashes.hash_boot_dir(boot)


class TestEntry:
    def test_a_failing_check_exits_one(self, monkeypatch):
        def fail(*_args):
            raise LimError("tampered")

        monkeypatch.setattr(transaction, "post", fail)
        assert entry.main(["post"]) == 1

    def test_the_pre_hook_reads_the_targets_from_stdin(self, monkeypatch):
        seen = []
        monkeypatch.setattr(transaction, "pre", lambda root, lines: seen.append((root, lines)))
        monkeypatch.setattr(sys, "stdin", io.StringIO("linux\nfirmware\n"))
        assert entry.main(["pre"]) == 0
        assert seen == [(Path("/"), ["linux", "firmware"])]
