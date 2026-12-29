import subprocess
from pathlib import Path

import pytest

from lim import config as lim_config
from tests.e2e.fixtures.account_fake import FailingAccountRun
from tests.e2e.qemu import _config, _harness, _tor_net
from tests.e2e.qemu._config import QemuSpec
from tests.e2e.qemu.boot import _unlock as boot_unlock
from tests.e2e.qemu.boot import _update as boot_update


def _spec(**overrides) -> QemuSpec:
    base = {
        "arch": "x86_64",
        "work_dir": Path("/work"),
        "image_path": Path("/work/image.raw"),
        "kernel_path": Path("/work/kernel"),
        "initramfs_path": Path("/work/initramfs"),
        "luks_uuid": "1111-UUID",
        "mapper_name": "cryptroot",
        "passphrase": "secret",
        "ssh_key_path": Path("/work/unlock_key"),
        "cpus": 2,
        "tor_control": None,
        "data_disks": (),
        "onion_address": "abcd.onion",
        "socks_port": 9052,
    }
    base.update(overrides)
    return QemuSpec(**base)


class TestKernelCmdline:
    def test_unlocks_the_luks_root_over_dhcp(self):
        line = _config.kernel_cmdline(_spec())
        assert "cryptdevice=UUID=1111-UUID:cryptroot" in line
        assert "root=/dev/mapper/cryptroot" in line
        assert ":eth0:dhcp" in line
        assert "console=ttyS0" in line

    def test_serial_console_is_last_so_marker_reaches_serial_log(self):
        line = _config.kernel_cmdline(_spec())
        assert line.index("console=tty0") < line.index("console=ttyS0")

    def test_aarch64_uses_amba_serial(self):
        assert "console=ttyAMA0" in _config.kernel_cmdline(_spec(arch="aarch64"))

    def test_debian_uses_crypttab_not_cryptdevice(self):
        line = _config.kernel_cmdline(_spec(os_family="debian"))
        assert "cryptdevice=" not in line
        assert "root=/dev/mapper/cryptroot" in line
        assert ":eth0:dhcp" in line
        assert line.index("console=tty0") < line.index("console=ttyS0")

    def test_a_plain_guest_starts_from_its_first_disk(self):
        assert "root=/dev/vda rw" in _config.kernel_cmdline(_spec(os_family="plain"))


class TestQemuArgv:
    def test_x86_uses_virtio_net_and_direct_kernel_boot(self):
        argv = _config.qemu_argv(_spec())
        assert argv[0] == "qemu-system-x86_64"
        assert "virtio-net-pci,netdev=net0" in argv
        assert "-kernel" in argv
        assert "/work/kernel" in argv
        assert "-initrd" in argv
        assert "/work/initramfs" in argv
        assert "file=/work/image.raw,if=virtio,format=raw" in argv
        assert f"file:{_spec().serial_log}" in argv
        assert "user,id=net0" in argv

    def test_aarch64_uses_virt_machine_and_net_device(self):
        argv = _config.qemu_argv(_spec(arch="aarch64"))
        assert argv[0] == "qemu-system-aarch64"
        assert "virt" in argv
        assert "virtio-net-device,netdev=net0" in argv

    def test_kvm_accel_is_emitted_when_requested(self):
        assert "kvm" in _config.qemu_argv(_spec(accel="kvm"))
        assert "kvm" not in _config.qemu_argv(_spec(accel="tcg"))

    def test_unknown_arch_raises(self):
        with pytest.raises(ValueError, match="Unsupported arch"):
            _config.qemu_argv(_spec(arch="riscv64"))


class TestQemuBinary:
    def test_derives_binary_per_arch(self):
        assert _config.qemu_binary("x86_64") == "qemu-system-x86_64"
        assert _config.qemu_binary("aarch64") == "qemu-system-aarch64"

    def test_unknown_arch_raises(self):
        with pytest.raises(ValueError, match="Unsupported arch"):
            _config.qemu_binary("riscv64")


class TestSshInvocation:
    def test_proxy_command_routes_through_socks5(self):
        proxy = _config.ssh_proxy_command(9052)
        assert "--proxy 127.0.0.1:9052" in proxy
        assert "--proxy-type socks5" in proxy

    def test_ssh_argv_targets_onion_via_key_and_proxy(self):
        argv = _config.ssh_argv(_spec())
        assert "root@abcd.onion" in argv
        assert "-i" in argv
        assert "/work/unlock_key" in argv
        assert any("ProxyCommand=" in part for part in argv)

    def test_arch_session_runs_no_remote_command(self):
        assert _config.ssh_argv(_spec())[-1] == "root@abcd.onion"

    def test_debian_session_runs_cryptroot_unlock(self):
        argv = _config.ssh_argv(_spec(unlock_command="cryptroot-unlock"))
        assert argv[-1] == "cryptroot-unlock"

    def test_a_command_of_the_running_system_gets_no_terminal_and_the_pinned_key(self):
        argv = _config.system_ssh_argv(_spec(direct_ssh_port=2222), "true")
        assert argv[-4:] == ["-p", "2222", "root@127.0.0.1", "true"]
        assert "-tt" not in argv
        assert "StrictHostKeyChecking=yes" in argv


class TestDirectTransport:
    def test_qemu_forwards_a_host_port_to_dropbear(self):
        argv = _config.qemu_argv(_spec(direct_ssh_port=2222))
        assert "user,id=net0,hostfwd=tcp:127.0.0.1:2222-:22" in argv

    def test_data_disks_come_after_the_disk_of_the_system(self):
        argv = _config.qemu_argv(_spec(data_disks=(Path("/work/a.img"), Path("/work/b.img"))))
        files = [part.split(",")[0] for part in argv if part.startswith("file=")]
        assert files[:3] == ["file=/work/image.raw", "file=/work/a.img", "file=/work/b.img"]

    def test_tor_transport_adds_no_hostfwd(self):
        argv = _config.qemu_argv(_spec())
        assert "user,id=net0" in argv
        assert not any("hostfwd" in part for part in argv)

    def test_ssh_argv_direct_connects_to_forwarded_port(self):
        argv = _config.ssh_argv(_spec(direct_ssh_port=2222))
        assert "root@127.0.0.1" in argv
        assert "-p" in argv
        assert "2222" in argv
        assert not any("ProxyCommand" in part for part in argv)


class TestBuildSources:
    def test_real_initcpio_source_directory_exists(self):
        assert (lim_config.CONFIGURATION_PATH / "initcpio" / "hook").is_file()

    def test_every_os_family_maps_to_a_tracked_build_script(self):
        qemu_dir = Path(_harness.__file__).resolve().parent
        tracked = subprocess.run(
            ["git", "ls-files", "--error-unmatch", *_harness._BUILD_SCRIPT.values()],
            cwd=qemu_dir,
            check=False,
            capture_output=True,
        )
        assert set(_harness._BUILD_SCRIPT) == set(_harness._UNLOCK_COMMAND)
        assert tracked.returncode == 0, tracked.stderr.decode()

    def test_real_initramfs_tools_source_directory_exists(self):
        hook = lim_config.CONFIGURATION_PATH / "initramfs-tools" / "premount"
        assert hook.is_file()


class TestOrchestratorGlue:
    def test_load_spec_reads_image_env(self, tmp_path):
        (tmp_path / "image.env").write_text(
            "LUKS_UUID=abc-123\n"
            "MAPPER_NAME=cryptroot\n"
            "ONION_ADDRESS=xyz.onion\n"
            "IMAGE=/w/image.raw\n"
            "KERNEL=/w/kernel\n"
            "INITRAMFS=/w/initramfs\n"
        )
        cfg = _harness.HarnessConfig(repo_root=Path("/repo"), work_dir=tmp_path)
        net = _tor_net.PublicTorClient(tmp_path, 9052)
        spec = _harness._load_spec(cfg, tmp_path / "k", net)
        assert spec.luks_uuid == "abc-123"
        assert spec.onion_address == "xyz.onion"
        assert spec.image_path == Path("/w/image.raw")
        assert spec.socks_port == 9052
        assert spec.tor_control == net.control_socket

    def test_env_parser_ignores_comments_and_blanks(self, tmp_path):
        env = tmp_path / "image.env"
        env.write_text("# a comment\n\nKEY=value\n")
        assert boot_unlock.parse_env_file(env) == {"KEY": "value"}

    def test_choose_accel_falls_back_to_tcg_for_foreign_arch(self):
        assert _harness.choose_accel("riscv64") == "tcg"

    def test_choose_accel_falls_back_to_tcg_without_kvm_access(self, monkeypatch):
        monkeypatch.setattr(_harness.os, "access", lambda _path, _mode: False)
        assert _harness.choose_accel(_harness.DEFAULT_ARCH) == "tcg"


class TestBootUpdateAccount:
    def test_lim_runs_as_a_throwaway_account_removed_although_the_step_fails(self, monkeypatch):
        run = FailingAccountRun(monkeypatch, "/dev/loop9", RuntimeError("boot-update step failed"))
        with pytest.raises(RuntimeError, match="boot-update step failed"):
            boot_update.update(_spec(), ["--rotate-onion"], [])
        run.assert_ran_as_a_removed_throwaway()


class TestChutneyParsing:
    def test_parse_socks_port_picks_first_nonzero(self, tmp_path):
        torrc = tmp_path / "torrc"
        torrc.write_text("SocksPort 0\nSocksPort 9008\n")
        assert _tor_net._parse_socks_port(torrc) == 9008

    def test_find_client_torrc_skips_relays(self, tmp_path):
        (tmp_path / "000a").mkdir()
        (tmp_path / "000a" / "torrc").write_text("SocksPort 0\n")
        (tmp_path / "001c").mkdir()
        (tmp_path / "001c" / "torrc").write_text("SocksPort 9010\n")
        found = _tor_net._find_client_torrc(tmp_path)
        assert found == tmp_path / "001c" / "torrc"
