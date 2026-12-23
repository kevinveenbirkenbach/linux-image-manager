import contextlib
import json
import os
import pwd
import shlex
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from lim.core.device import Device, PluggedDisk
from lim.core.errors import LimError
from lim.image import wizard
from lim.image.acquire import transfer
from lim.image.initramfs import keygen, mkinitcpio
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.plan import ImagePlan
from lim.image.security import hostkeys, unlock
from lim.image.session import ImageSession

ECDSA = "ecdsa-sha2-nistp256 AAAAE2VjZHNh root@pi"
RSA = "ssh-rsa AAAAB3NzaC1yc2E root@pi"


def _owner(home):
    return pwd.struct_passwd(("op", "x", os.getuid(), os.getgid(), "", str(home), "/bin/sh"))


class TestKnownHosts:
    def test_replaces_only_the_alias_and_drops_comments(self):
        text = "boot.pi ssh-rsa OLD\nboot.other ssh-rsa KEEP\n"
        result = hostkeys.replace_known_hosts(text, "boot.pi", [ECDSA])
        assert result == "boot.other ssh-rsa KEEP\nboot.pi ecdsa-sha2-nistp256 AAAAE2VjZHNh\n"


class TestConfigBlock:
    def test_rerun_replaces_block_and_keeps_user_config(self):
        user = "Host galaxyserver\n  User administrator"
        once = hostkeys.replace_config_block(user, "boot.pi", "Host boot.pi\n  HostName a\n")
        twice = hostkeys.replace_config_block(once, "boot.pi", "Host boot.pi\n  HostName b\n")
        assert twice.startswith("Host galaxyserver\n  User administrator\n")
        assert twice.count("Host boot.pi") == 1
        assert "HostName b" in twice
        assert "HostName a" not in twice

    def test_block_checks_strictly_against_the_lim_known_hosts(self, tmp_path):
        block = hostkeys.config_block("boot.pi", "x.onion", "/k/id", tmp_path / "kh")
        assert "HostKeyAlias boot.pi" in block
        assert f"UserKnownHostsFile {tmp_path / 'kh'}" in block
        assert "StrictHostKeyChecking yes" in block
        assert "IdentityFile /k/id" in block


class TestPin:
    def test_writes_private_files_under_the_owner_home(self, tmp_path):
        alias = hostkeys.pin(_owner(tmp_path), "pi", "x.onion", "", [ECDSA])
        known_hosts = tmp_path / hostkeys.KNOWN_HOSTS_SUBPATH
        ssh_config = tmp_path / hostkeys.SSH_CONFIG_SUBPATH
        assert alias == "boot.pi"
        assert known_hosts.read_text() == "boot.pi ecdsa-sha2-nistp256 AAAAE2VjZHNh\n"
        assert "Host boot.pi\n  HostName x.onion\n" in ssh_config.read_text()
        assert "IdentityFile" not in ssh_config.read_text()
        assert known_hosts.stat().st_mode & 0o777 == 0o600
        assert ssh_config.stat().st_mode & 0o777 == 0o600

    def test_a_linked_ssh_config_stays_linked(self, tmp_path):
        dotfile = tmp_path / "dotfiles" / "ssh_config"
        dotfile.parent.mkdir()
        dotfile.write_text("Host other\n")
        ssh_config = tmp_path / hostkeys.SSH_CONFIG_SUBPATH
        ssh_config.parent.mkdir()
        ssh_config.symlink_to(dotfile)
        hostkeys.pin(_owner(tmp_path), "pi", "x.onion", "", [ECDSA])
        assert ssh_config.is_symlink()
        assert "Host other\n" in dotfile.read_text()
        assert "Host boot.pi\n" in dotfile.read_text()

    def test_a_linked_lock_folder_is_refused_and_left_alone(self, tmp_path):
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        lock_folder = (tmp_path / "home" / hostkeys.LOCK_SUBPATH).parent
        lock_folder.parent.mkdir(parents=True)
        lock_folder.symlink_to(elsewhere)
        with pytest.raises(NotADirectoryError), hostkeys.trust_lock(_owner(tmp_path / "home")):
            pass
        assert list(elsewhere.iterdir()) == []

    def test_concurrent_pins_under_one_account_keep_both_aliases(self, tmp_path, monkeypatch):
        both_read = threading.Barrier(2, timeout=1)
        replace = hostkeys.replace_known_hosts

        def replace_after_both_read(text, alias, public_keys):
            with contextlib.suppress(threading.BrokenBarrierError):
                both_read.wait()
            return replace(text, alias, public_keys)

        monkeypatch.setattr(hostkeys, "replace_known_hosts", replace_after_both_read)
        owner = _owner(tmp_path)
        with ThreadPoolExecutor(max_workers=2) as pool:
            pins = [pool.submit(hostkeys.pin, owner, name, "x.onion", "", [ECDSA]) for name in "ab"]
            aliases = {future.result() for future in pins}
        known_hosts = tmp_path / hostkeys.KNOWN_HOSTS_SUBPATH
        ssh_config = (tmp_path / hostkeys.SSH_CONFIG_SUBPATH).read_text()
        assert {alias for alias in aliases if hostkeys.is_pinned(known_hosts, alias)} == aliases
        assert {alias for alias in aliases if f"Host {alias}\n" in ssh_config} == aliases

    def _wizard_save(self, tmp_path, monkeypatch, pubkey, *, replace):
        monkeypatch.setattr(wizard.pwd, "getpwnam", lambda _name: _owner(tmp_path))
        session = ImageSession(Device("sda"))
        session.root_mount_path = tmp_path / "root"
        session.root_partition_uuid = "uuid-a"
        (session.root_mount_path / "etc/ssh").mkdir(parents=True)
        (session.root_mount_path / "etc/ssh/ssh_host_ecdsa_key.pub").write_text(ECDSA + "\n")
        answers = wizard._Answers("op", None, pubkey, "pi", "pi", "", replace_record=replace)
        plan = ImagePlan(distribution="arch")
        return wizard._save_unlock_record(plan, answers, session, "pi", "x.onion")

    def _wizard_record(self, tmp_path, monkeypatch):
        assert self._wizard_save(tmp_path, monkeypatch, tmp_path / "id.pub", replace=False) is True
        return next((tmp_path / unlock.RECORDS_SUBPATH).glob("*.json"))

    def _record_of_another_run(self, tmp_path):
        other = {"target": "other.onion", "key": "/k", "luks_uuid": "uuid-other"}
        unlock.save_record(tmp_path, os.getuid(), os.getgid(), "pi", other)
        return tmp_path / unlock.RECORDS_SUBPATH / "pi.json"

    def test_record_saved_by_another_run_meanwhile_is_kept(self, tmp_path, monkeypatch):
        record = self._record_of_another_run(tmp_path)
        before = record.read_text()
        assert self._wizard_save(tmp_path, monkeypatch, tmp_path / "id.pub", replace=False) is False
        assert record.read_text() == before
        assert not (tmp_path / hostkeys.KNOWN_HOSTS_SUBPATH).exists()

    def test_confirmed_replacement_overwrites_the_record(self, tmp_path, monkeypatch):
        record = self._record_of_another_run(tmp_path)
        assert self._wizard_save(tmp_path, monkeypatch, tmp_path / "id.pub", replace=True) is True
        assert json.loads(record.read_text())["luks_uuid"] == "uuid-a"

    def test_wizard_pins_under_the_alias_remote_unlock_uses(self, tmp_path, monkeypatch):
        name = self._wizard_record(tmp_path, monkeypatch).stem
        pinned = (tmp_path / hostkeys.KNOWN_HOSTS_SUBPATH).read_text()
        assert pinned.startswith(f"{hostkeys.host_key_alias(name)} ")

    @pytest.mark.parametrize("key_name", ["id.pub", "pi_key"])
    def test_unsaved_record_leaves_no_pin_and_names_the_key_to_recover(
        self, tmp_path, monkeypatch, capsys, key_name
    ):
        records = tmp_path / unlock.RECORDS_SUBPATH
        records.parent.mkdir(parents=True)
        records.write_text("")
        pubkey = tmp_path / "ssh keys" / key_name
        assert self._wizard_save(tmp_path, monkeypatch, pubkey, replace=False) is False
        assert not (tmp_path / hostkeys.KNOWN_HOSTS_SUBPATH).exists()
        assert not (tmp_path / hostkeys.SSH_CONFIG_SUBPATH).exists()
        command = "".join(capsys.readouterr()).split(" run ", 1)[1].split(" to record", 1)[0]
        assert shlex.split(command)[-2:] == ["--authorized-key", str(pubkey)]

    def test_summary_offers_no_unlock_command_without_a_saved_record(self, tmp_path, capsys):
        answers = wizard._Answers(
            "op", Device("sda"), tmp_path / "id.pub", "pi", "pi", "", replace_record=False
        )
        wizard._print_summary(answers, "pi", "x.onion", recorded=False)
        assert "remote-unlock" not in "".join(capsys.readouterr())

    def test_wizard_record_belongs_to_its_disk_from_the_start(self, tmp_path, monkeypatch):
        record = self._wizard_record(tmp_path, monkeypatch)
        with pytest.raises(LimError, match="belongs to the disk with LUKS UUID uuid-a"):
            unlock.disk_record(record, "uuid-b")


class TestOnionAddress:
    def _staged(self, tmp_path, content):
        hostname = tmp_path / keygen.ONION_STAGING_DIR / "hostname"
        hostname.parent.mkdir(parents=True)
        hostname.write_text(content)
        return tmp_path

    def test_a_v3_address_from_the_image_is_kept(self, tmp_path):
        address = "a" * 56 + ".onion"
        assert keygen.generate_onion_keys(self._staged(tmp_path, address + "\n")) == address

    @pytest.mark.parametrize(
        "content",
        ["x.onion\n", f"{'a' * 56}.onion\n  ProxyCommand sh -c id\n", "root:$6$hash:19000::\n"],
    )
    def test_anything_else_never_reaches_the_ssh_config(self, tmp_path, content):
        with pytest.raises(LimError, match="no v3 onion address"):
            keygen.generate_onion_keys(self._staged(tmp_path, content))


class TestBackendHostKeys:
    def test_mkinitcpio_creates_ssh_keys_before_the_build(self, tmp_path, fake_runner):
        (tmp_path / "etc").mkdir()
        hooks = f"{mkinitcpio.MKINITCPIO_HOOKS_PREFIX} {mkinitcpio.MKINITCPIO_HOOKS_SUFFIX}"
        (tmp_path / "etc/mkinitcpio.conf").write_text(f"MODULES=()\nBINARIES=()\nHOOKS=({hooks})\n")
        backend = MkinitcpioBackend()
        backend.configure_initramfs(ImagePlan(raspberry_pi_version="4"), tmp_path)
        backend.create_initramfs(tmp_path)
        steps = [cmd[4:] for cmd in fake_runner.commands() if cmd[0] == "chroot"]
        assert steps == [["ssh-keygen", "-A"], ["mkinitcpio", "-vP"]]

    def test_mkinitcpio_reads_the_keys_dropbear_converts(self, tmp_path):
        ssh_dir = tmp_path / "etc/ssh"
        ssh_dir.mkdir(parents=True)
        (ssh_dir / "ssh_host_ecdsa_key.pub").write_text(ECDSA + "\n")
        (ssh_dir / "ssh_host_ed25519_key.pub").write_text("ssh-ed25519 NOT_SERVED\n")
        assert MkinitcpioBackend().host_public_keys(tmp_path) == [ECDSA]

    def test_initramfs_tools_reads_dropbear_keys_in_the_chroot(self, tmp_path, fake_runner):
        key_dir = tmp_path / "etc/dropbear/initramfs"
        key_dir.mkdir(parents=True)
        (key_dir / "dropbear_rsa_host_key").write_bytes(b"binary")
        fake_runner.outputs = {"dropbearkey": f"Public key portion is:\n{RSA}\nFingerprint: x"}
        assert InitramfsToolsBackend().host_public_keys(tmp_path) == [RSA]
        assert fake_runner.find("chroot", "dropbearkey", "/etc/dropbear/initramfs/")


class TestStockHostKeys:
    def test_host_keys_shipped_in_the_image_are_removed(self, tmp_path, fake_runner):
        ssh = tmp_path / "etc/ssh"
        ssh.mkdir(parents=True)
        (ssh / "ssh_host_ecdsa_key").write_text("stock")
        (ssh / "ssh_host_ecdsa_key.pub").write_text(ECDSA)
        (ssh / "sshd_config").write_text("")
        transfer.drop_stock_host_keys(tmp_path)
        assert fake_runner.find("rm", str(ssh / "ssh_host_ecdsa_key"), "ssh_host_ecdsa_key.pub")
        assert not fake_runner.find("rm", "sshd_config")

    def test_symlinked_ssh_folder_never_reaches_the_build_host(self, tmp_path, fake_runner):
        (tmp_path / "etc").mkdir()
        (tmp_path / "etc/ssh").symlink_to("/etc/ssh")
        with pytest.raises(LimError, match="symlink"):
            transfer.drop_stock_host_keys(tmp_path)
        assert fake_runner.calls == []

    def test_symlinked_boot_never_moves_the_build_host_boot(self, tmp_path, fake_runner):
        session = ImageSession(PluggedDisk("sda", "plugged"))
        session.boot_mount_path = tmp_path / "boot"
        session.root_mount_path = tmp_path / "root"
        session.root_mount_path.mkdir()
        (session.root_mount_path / "boot").symlink_to("/boot")
        plan = ImagePlan(distribution="arch", image_name="arch.tar.gz", root_filesystem="ext4")
        with pytest.raises(LimError, match="symlink"):
            transfer.transfer_arch_image(plan, session)
        assert not fake_runner.find("mv")

    def test_image_without_host_keys_needs_no_removal(self, tmp_path, fake_runner):
        transfer.drop_stock_host_keys(tmp_path)
        assert fake_runner.calls == []
