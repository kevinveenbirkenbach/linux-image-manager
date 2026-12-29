import re

import pytest

from lim.core.errors import LimError
from lim.image import crossarch
from lim.image.initramfs import detect_backend
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.mkinitcpio import DROPBEAR_KEY_TYPES, MkinitcpioBackend
from lim.image.initramfs.update import files
from lim.image.initramfs.update.options import BootUpdateOptions

OLD_KEY = "ssh-ed25519 AAAAold old@host"
NEW_KEY = "ssh-ed25519 AAAAnew new@host"


def _options(*keys, replace=False, add_tor=False):
    return BootUpdateOptions(
        check=False,
        add_tor_unlock=add_tor,
        authorized_keys=tuple(keys),
        replace_authorized_keys=replace,
        rotate_onion=False,
        rotate_host_keys=False,
        rotate_system_host_keys=False,
        unlock_target=None,
        accept_boot_files=(),
        auto_confirm=False,
    )


def _elf(machine: int) -> bytes:
    return b"\x7fELF" + bytes([2, 1]) + bytes(12) + machine.to_bytes(2, "little") + bytes(44)


def _key_file(tmp_path, name, text):
    path = tmp_path / "keys" / f"{name}.pub"
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"{text}\n")
    return path


class TestDetection:
    def test_initramfs_tools_image(self, tmp_path):
        (tmp_path / "etc/initramfs-tools").mkdir(parents=True)
        assert isinstance(detect_backend(tmp_path), InitramfsToolsBackend)

    def test_mkinitcpio_image(self, tmp_path):
        (tmp_path / "etc").mkdir()
        (tmp_path / "etc/mkinitcpio.conf").write_text("HOOKS=()\n")
        assert isinstance(detect_backend(tmp_path), MkinitcpioBackend)

    def test_unknown_image_names_both_paths(self, tmp_path):
        with pytest.raises(LimError, match=r"etc/initramfs-tools.*etc/mkinitcpio\.conf"):
            detect_backend(tmp_path)

    @pytest.mark.parametrize(
        ("machine", "expected"), [(183, "aarch64"), (40, "armv7"), (62, "x86_64")]
    )
    def test_architecture_from_the_elf_header(self, tmp_path, machine, expected):
        (tmp_path / "usr/bin").mkdir(parents=True)
        (tmp_path / "usr/bin/env").write_bytes(_elf(machine) + bytes(64))
        assert crossarch.image_architecture(tmp_path) == expected

    def test_unknown_machine_is_refused(self, tmp_path):
        (tmp_path / "usr/bin").mkdir(parents=True)
        (tmp_path / "usr/bin/env").write_bytes(_elf(8))
        with pytest.raises(LimError, match="machine 8"):
            crossarch.image_architecture(tmp_path)

    def test_symlinked_env_falls_back_to_busybox(self, tmp_path):
        (tmp_path / "usr/bin").mkdir(parents=True)
        (tmp_path / "bin").mkdir()
        (tmp_path / "bin/busybox").write_bytes(_elf(183))
        (tmp_path / "usr/bin/env").symlink_to("/bin/busybox")
        assert crossarch.image_architecture(tmp_path) == "aarch64"

    def test_only_symlinked_probes_are_refused(self, tmp_path):
        (tmp_path / "usr/bin").mkdir(parents=True)
        (tmp_path / "usr/bin/env").symlink_to("/usr/bin/env")
        with pytest.raises(LimError, match="plain file"):
            crossarch.image_architecture(tmp_path)


class TestAuthorizedKeys:
    def test_merge_appends_a_key_once(self):
        once = files.merged_keys(f"{OLD_KEY}\n", [NEW_KEY], replace=False)
        assert once == f"{OLD_KEY}\n{NEW_KEY}\n"
        assert files.merged_keys(once, [NEW_KEY], replace=False) == once

    def test_replace_keeps_only_the_given_keys(self):
        assert files.merged_keys(f"{OLD_KEY}\n", [NEW_KEY], replace=True) == f"{NEW_KEY}\n"

    def test_second_write_is_byte_identical(self, tmp_path):
        backend = InitramfsToolsBackend()
        path = backend.authorized_keys_path(tmp_path)
        path.parent.mkdir(parents=True)
        path.write_text(OLD_KEY)
        options = _options(_key_file(tmp_path, "new", NEW_KEY))
        files.write_authorized_keys(backend, tmp_path, options)
        first = path.read_bytes()
        files.write_authorized_keys(backend, tmp_path, options)
        assert path.read_bytes() == first == f"{OLD_KEY}\n{NEW_KEY}\n".encode()
        assert path.stat().st_mode & 0o777 == 0o600

    def test_private_key_is_refused(self, tmp_path):
        backend = MkinitcpioBackend()
        private = _key_file(tmp_path, "id", "-----BEGIN OPENSSH PRIVATE KEY-----")
        with pytest.raises(LimError, match="private key"):
            files.write_authorized_keys(backend, tmp_path, _options(private))
        assert not backend.authorized_keys_path(tmp_path).exists()

    @pytest.mark.parametrize("data", [b"\xff\xfe\x00", None])
    def test_binary_or_unreadable_key_path_is_refused_naming_it(self, tmp_path, data):
        path = tmp_path / "id.pub"
        if data is None:
            path.mkdir()
        else:
            path.write_bytes(data)
        with pytest.raises(LimError, match=re.escape(str(path))):
            files.public_key(path)


class TestCheck:
    def _install_tor(self, backend, root):
        for source, target, _ in backend.tor_files(root):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())

    def test_current_image_reports_current(self, tmp_path):
        backend = InitramfsToolsBackend()
        self._install_tor(backend, tmp_path)
        assert files.report(backend, tmp_path, tmp_path / "boot", _options()) is True

    def test_changed_and_missing_files_are_reported(self, tmp_path, capsys):
        backend = InitramfsToolsBackend()
        self._install_tor(backend, tmp_path)
        tor = backend.tor_files(tmp_path)
        tor[0][1].write_text("old hook\n")
        tor[1][1].unlink()
        assert files.report(backend, tmp_path, tmp_path / "boot", _options()) is False
        out = capsys.readouterr().out
        assert "changed  /etc/initramfs-tools/hooks/tor" in out
        assert "missing  /etc/initramfs-tools/scripts/init-premount/tor" in out
        assert "current  /etc/initramfs-tools/scripts/init-bottom/tor" in out

    def test_image_without_tor_lists_tor_only_when_adding(self, tmp_path):
        backend = MkinitcpioBackend()
        assert files.desired_files(backend, tmp_path, _options()) == []
        added = files.desired_files(backend, tmp_path, _options(add_tor=True))
        assert [desired.target for desired in added] == [
            t for _, t, _ in backend.tor_files(tmp_path)
        ]


class TestBackendBootSteps:
    def test_initramfs_tools_adds_tor_ntp_once(self, tmp_path):
        (tmp_path / "cmdline.txt").write_text("console=tty1 root=/dev/mapper/x\n")
        backend = InitramfsToolsBackend()
        backend.enable_tor_boot(tmp_path, tmp_path)
        once = (tmp_path / "cmdline.txt").read_text()
        backend.enable_tor_boot(tmp_path, tmp_path)
        assert (tmp_path / "cmdline.txt").read_text() == once
        assert once.count("tor_ntp=") == 1

    def test_initramfs_tools_without_cmdline_writes_nothing(self, tmp_path):
        InitramfsToolsBackend().enable_tor_boot(tmp_path, tmp_path)
        assert list(tmp_path.iterdir()) == []

    def test_mkinitcpio_adds_the_tor_hook_once(self, tmp_path):
        (tmp_path / "etc").mkdir()
        conf = tmp_path / "etc/mkinitcpio.conf"
        conf.write_text("HOOKS=(base sleep netconf dropbear encryptssh filesystems)\n")
        backend = MkinitcpioBackend()
        backend.enable_tor_boot(tmp_path, tmp_path)
        backend.enable_tor_boot(tmp_path, tmp_path)
        assert (
            conf.read_text() == "HOOKS=(base sleep netconf tor dropbear encryptssh filesystems)\n"
        )

    def test_initramfs_tools_rotation_regenerates_every_dropbear_key(self, tmp_path, fake_runner):
        key_dir = tmp_path / "etc/dropbear/initramfs"
        key_dir.mkdir(parents=True)
        (key_dir / "dropbear_ed25519_host_key").write_bytes(b"old")
        InitramfsToolsBackend().rotate_host_keys(tmp_path)
        assert not (key_dir / "dropbear_ed25519_host_key").exists()
        generated = [cmd[cmd.index("dropbearkey") + 2] for cmd in fake_runner.find("dropbearkey")]
        assert generated == ["ed25519", "ecdsa", "rsa"]

    def test_mkinitcpio_reads_only_the_active_hooks_array(self, tmp_path):
        (tmp_path / "etc").mkdir()
        conf = tmp_path / "etc/mkinitcpio.conf"
        conf.write_text("# HOOKS=(netconf tor dropbear encryptssh)\nHOOKS=(netconf\tdropbear)\n")
        MkinitcpioBackend().enable_tor_boot(tmp_path, tmp_path)
        assert conf.read_text().splitlines()[1] == "HOOKS=(netconf\ttor dropbear)"

    def test_mkinitcpio_reads_quoted_hooks_and_skips_commented_ones(self, tmp_path):
        (tmp_path / "etc").mkdir()
        conf = tmp_path / "etc/mkinitcpio.conf"
        conf.write_text('HOOKS=(base "tor" dropbear)\n')
        assert MkinitcpioBackend().tor_boot_enabled(tmp_path) is True
        conf.write_text("HOOKS=(base\n# tor\ndropbear)\n")
        assert MkinitcpioBackend().tor_boot_enabled(tmp_path) is False

    @pytest.mark.parametrize(
        ("hooks", "enabled"),
        [
            ("HOOKS=(base \\\ntor dropbear)\n", True),
            ("HOOKS=(base # old \\\ntor dropbear)\n", True),
            ("HOOKS=(base \\\n# tor\ndropbear)\n", False),
        ],
    )
    def test_mkinitcpio_joins_continued_hook_lines_like_bash(self, tmp_path, hooks, enabled):
        (tmp_path / "etc").mkdir()
        (tmp_path / "etc/mkinitcpio.conf").write_text(hooks)
        assert MkinitcpioBackend().tor_boot_enabled(tmp_path) is enabled

    def test_mkinitcpio_adds_tor_before_the_active_dropbear_hook(self, tmp_path):
        (tmp_path / "etc").mkdir()
        conf = tmp_path / "etc/mkinitcpio.conf"
        conf.write_text('HOOKS=(base\n# dropbear\n"dropbear")\n')
        MkinitcpioBackend().enable_tor_boot(tmp_path, tmp_path)
        assert conf.read_text() == 'HOOKS=(base\n# dropbear\ntor "dropbear")\n'

    def test_mkinitcpio_without_a_dropbear_hook_is_refused(self, tmp_path):
        (tmp_path / "etc").mkdir()
        (tmp_path / "etc/mkinitcpio.conf").write_text("HOOKS=(base udev filesystems)\n")
        with pytest.raises(LimError, match="no dropbear hook"):
            MkinitcpioBackend().enable_tor_boot(tmp_path, tmp_path)

    def test_initramfs_tools_rotation_renews_both_key_directories(self, tmp_path, fake_runner):
        for key_dir in ("etc/dropbear/initramfs", "etc/dropbear-initramfs"):
            (tmp_path / key_dir).mkdir(parents=True)
        InitramfsToolsBackend().rotate_host_keys(tmp_path)
        assert len(fake_runner.find("dropbearkey", "/etc/dropbear/initramfs/")) == 3
        assert len(fake_runner.find("dropbearkey", "/etc/dropbear-initramfs/")) == 3

    def test_initramfs_tools_rotation_needs_a_key_directory(self, tmp_path):
        with pytest.raises(LimError, match="No dropbear initramfs key directory"):
            InitramfsToolsBackend().rotate_host_keys(tmp_path)

    def test_mkinitcpio_rotation_regenerates_only_the_declared_keys(self, tmp_path, fake_runner):
        (tmp_path / "etc/ssh").mkdir(parents=True)
        (tmp_path / "etc/ssh/ssh_host_rsa_key").write_bytes(b"old")
        (tmp_path / "etc/ssh/ssh_host_rsa_key.pub").write_bytes(b"old")
        MkinitcpioBackend().rotate_host_keys(tmp_path)
        assert list((tmp_path / "etc/ssh").iterdir()) == []
        generated = [cmd[cmd.index("-t") + 1] for cmd in fake_runner.find("chroot", "ssh-keygen")]
        assert generated == list(DROPBEAR_KEY_TYPES)
