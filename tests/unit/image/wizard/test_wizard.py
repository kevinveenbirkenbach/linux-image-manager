import pytest

from lim import cli
from lim.core import profiles
from lim.core.device import ERASED, Device, PluggedDisk, unfinished
from lim.core.errors import LimError
from lim.image import wizard
from lim.image.acquire import choosers, transfer
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.plan import ImagePlan
from lim.image.security import unlock
from lim.image.session import ImageSession

PHRASE = "correct horse"


def _session(tmp_path):
    session = ImageSession(PluggedDisk("sda", "plugged"))
    session.working_folder = tmp_path
    session.boot_mount_path = tmp_path / "boot"
    session.root_mount_path = tmp_path / "root"
    session.boot_mount_path.mkdir()
    session.root_mount_path.mkdir()
    return session


class TestTransferDiskImage:
    def test_builds_encrypted_layout_and_copies_partitions(
        self, tmp_path, fake_runner, monkeypatch
    ):
        monkeypatch.setattr(transfer.shutil, "which", {"udevadm": "/usr/bin/udevadm"}.get)
        fake_runner.outputs = {
            "losetup -Pf": "/dev/loop9",
            "-s TYPE": "crypto_LUKS",
            "-s UUID": "ROOTUUID",
        }
        session = _session(tmp_path)
        plan = ImagePlan(
            distribution="raspios",
            image_name="raspios_lite_arm64_latest.img.xz",
            root_filesystem="ext4",
            boot_size="+512M",
        )
        plan.image_folder = tmp_path
        session.luks_passphrase = PHRASE

        transfer.transfer_disk_image(plan, session)

        unlocking = [(cmd, text) for _, cmd, text in fake_runner.calls if cmd[0] == "cryptsetup"]
        assert [text for _, text in unlocking] == [f"{PHRASE}\n"] * 2
        assert not any(PHRASE in " ".join(cmd) for cmd, _ in unlocking)
        commands = fake_runner.commands()
        attached = commands.index(fake_runner.find("losetup", "-Pf", "--show")[0])
        settled = commands[attached + 1 : attached + 3]
        assert [cmd[:2] for cmd in settled] == [["udevadm", "settle"], ["mount", "-o"]]
        assert fake_runner.find("mount", "-o", "ro", "/dev/loop9p1")
        assert fake_runner.find("mount", "-o", "ro", "/dev/loop9p2")
        assert fake_runner.find("fdisk", "/dev/sda")
        assert fake_runner.find("mkfs.vfat", "/dev/sda1")
        assert fake_runner.find("cryptsetup", "luksFormat")
        assert fake_runner.find("cryptsetup", "luksOpen")
        assert fake_runner.find("mkfs.ext4")
        assert fake_runner.find("cp", "-a", "source-root")
        assert fake_runner.find("cp", "-a", "source-boot")
        assert fake_runner.find("losetup", "-d", "/dev/loop9")
        assert unfinished() == {"/dev/sda": ERASED}

    def test_a_forgotten_passphrase_encrypts_nothing(self, tmp_path, fake_runner):
        with pytest.raises(LimError, match="No passphrase"):
            transfer._create_encrypted_layout(ImagePlan(), _session(tmp_path))
        assert fake_runner.find("cryptsetup") == []

    def test_copy_tree_uses_rsync_with_progress(self, fake_runner, monkeypatch):
        monkeypatch.setattr(transfer.shutil, "which", lambda _name: "/usr/bin/rsync")
        transfer._copy_tree("/src", "/dst", ["-aHAX"])
        assert fake_runner.find("rsync", "-aHAX", "--info=progress2", "/src/", "/dst/")

    def test_copy_tree_falls_back_to_cp(self, fake_runner, monkeypatch):
        monkeypatch.setattr(transfer.shutil, "which", lambda _name: None)
        transfer._copy_tree("/src", "/dst", ["-a"])
        assert fake_runner.find("cp", "-a", "/src/.", "/dst")

    def test_encrypted_non_arch_dispatches_to_disk_image(self, tmp_path, monkeypatch):
        calls = []
        monkeypatch.setattr(
            transfer, "transfer_disk_image", lambda plan, _session: calls.append(plan.distribution)
        )
        plan = ImagePlan(distribution="moode", encrypt_system=True)
        transfer.transfer_image(plan, _session(tmp_path))
        assert calls == ["moode"]

    def test_arch_uses_tarball_path_not_disk_image(self, tmp_path, monkeypatch):
        disk, arch = [], []
        monkeypatch.setattr(
            transfer, "transfer_disk_image", lambda plan, _session: disk.append(plan)
        )
        monkeypatch.setattr(
            transfer, "transfer_arch_image", lambda plan, _session: arch.append(plan)
        )
        plan = ImagePlan(distribution="arch", encrypt_system=True)
        transfer.transfer_image(plan, _session(tmp_path))
        assert len(arch) == 1
        assert disk == []

    def test_a_transfer_asks_and_wipes_nothing_by_itself(self, tmp_path, fake_runner, monkeypatch):
        monkeypatch.setattr(transfer, "transfer_disk_image", lambda _plan, _session: None)
        plan = ImagePlan(distribution="raspios", encrypt_system=True)
        transfer.transfer_image(plan, _session(tmp_path))
        assert not fake_runner.find("wipefs")

    def test_a_download_does_not_ask(self, tmp_path, fake_runner):
        plan = ImagePlan(distribution="raspios", image_name="x.img.xz", source_url="http://h/x")
        plan.image_folder = tmp_path
        transfer.download_image(plan, again=False)
        assert fake_runner.find("wget", "http://h/x")


class TestBootFstabFix:
    def test_repoints_boot_line_to_new_uuid(self, tmp_path):
        session = _session(tmp_path)
        session.boot_partition_uuid = "BOOTUUID"
        (session.root_mount_path / "etc").mkdir()
        (session.root_mount_path / "etc/fstab").write_text(
            "PARTUUID=aa-02  /  ext4  defaults  0  1\n"
            "PARTUUID=aa-01  /boot/firmware  vfat  defaults  0  2\n"
        )
        transfer._fix_boot_fstab(session)
        fstab = (session.root_mount_path / "etc/fstab").read_text()
        assert "UUID=BOOTUUID  /boot/firmware" in fstab
        assert "PARTUUID=aa-01" not in fstab
        assert "PARTUUID=aa-02  /  ext4" in fstab

    def test_image_fstab_symlink_to_host_is_refused(self, tmp_path):
        session = _session(tmp_path)
        host_fstab = tmp_path / "host-fstab"
        host_fstab.write_text("UUID=HOST  /boot  vfat  defaults  0  2\n")
        (session.root_mount_path / "etc").mkdir()
        (session.root_mount_path / "etc/fstab").symlink_to(host_fstab)
        with pytest.raises(LimError, match="Refusing to follow the symlink"):
            transfer._fix_boot_fstab(session)
        assert host_fstab.read_text() == "UUID=HOST  /boot  vfat  defaults  0  2\n"


class TestRegisterEncryptedRootStockFstab:
    def test_existing_root_line_is_replaced_not_duplicated(self, tmp_path):
        session = ImageSession(Device("sda"))
        session.root_mapper_name = "cryptroot"
        session.root_partition_uuid = "ROOT-UUID"
        root = tmp_path / "root"
        (root / "etc").mkdir(parents=True)
        (root / "etc/fstab").write_text("PARTUUID=aa-02  /  ext4  defaults  0  1\n")
        plan = ImagePlan(distribution="raspios", root_filesystem="ext4")

        InitramfsToolsBackend().register_encrypted_root(plan, session, root)

        fstab = (root / "etc/fstab").read_text()
        assert fstab.count("  /  ") == 1
        assert "/dev/mapper/cryptroot  /  ext4" in fstab
        assert "PARTUUID=aa-02" not in fstab


class TestWizardSteps:
    def test_build_authorized_keys_copies_pubkey(self, tmp_path):
        pubkey = tmp_path / "id.pub"
        pubkey.write_text("ssh-ed25519 AAAA user@host\n")
        result = wizard._build_authorized_keys(_session(tmp_path), pubkey)
        assert result.read_text() == "ssh-ed25519 AAAA user@host\n"

    def test_apply_system_config_sets_hostname_and_enables_ssh(self, tmp_path):
        session = _session(tmp_path)
        (session.root_mount_path / "etc").mkdir()
        hostname = wizard._apply_system_config(session, "pi-tor")
        assert hostname == "pi-tor"
        assert (session.root_mount_path / "etc/hostname").read_text() == "pi-tor\n"
        assert (session.boot_mount_path / "ssh").is_file()

    def test_configure_login_user_passes_user_key_and_drop_in(self, tmp_path, fake_runner):
        pubkey = tmp_path / "id.pub"
        pubkey.write_text("ssh-ed25519 AAAA user@host\n")
        session = _session(tmp_path)
        (session.root_mount_path / "etc/ssh").mkdir(parents=True)
        (session.root_mount_path / "etc/ssh/sshd_config").touch()
        wizard._configure_login_user(session, "kevin", "secret", pubkey)
        [script_call, _] = fake_runner.find("chroot", "/bin/bash", "-s", "--")
        assert script_call[-3:] == ["kevin", "ssh-ed25519 AAAA user@host", wizard.SUDOERS_DROP_IN]

    def test_configure_login_user_sets_the_password_through_stdin(self, tmp_path, fake_runner):
        pubkey = tmp_path / "id.pub"
        pubkey.write_text("ssh-ed25519 AAAA user@host\n")
        wizard._configure_login_user(_session(tmp_path), "pi", "it's secret", pubkey)
        passwords = [text for _, cmd, text in fake_runner.calls if cmd[-1] == "chpasswd"]
        assert passwords == ["pi:it's secret\n"]
        assert not any("secret" in " ".join(cmd) for cmd in fake_runner.commands())

    @pytest.mark.usefixtures("fake_runner")
    def test_select_target_aborts_on_mismatch(self, answers, monkeypatch):
        monkeypatch.setattr(wizard.device_module, "select_whole_disk", lambda: Device("sda"))
        answers("typo")
        with pytest.raises(LimError, match="typed name is not"):
            wizard._select_target()

    def test_select_target_plans_the_erase(self, planned, monkeypatch):
        monkeypatch.setattr(wizard.device_module, "select_whole_disk", lambda: Device("sda"))
        assert wizard._select_target() == PluggedDisk("sda", "plugged")
        assert planned == [(Device("sda"), wizard.write_plan.ERASES_DEVICE)]


@pytest.mark.parametrize("refused", ["../x", "my pi", "-pi"])
def test_a_hostname_that_is_none_is_asked_again(tmp_path, answers, monkeypatch, refused):
    monkeypatch.setattr(unlock, "records_dir", lambda _home: tmp_path)
    answers(refused, "pi")
    assert wizard._ask_hostname("root", auto_confirm=False) == ("pi", False)


GUIDED_PROFILES = [name for name in profiles.names() if profiles.load(name).command == "guided"]
IMAGE_PROFILES = [name for name in profiles.names() if profiles.load(name).source is not None]


@pytest.mark.parametrize("name", IMAGE_PROFILES)
def test_a_profile_preselects_the_plan_its_prompts_would_build(name, answers):
    source = profiles.load(name).source
    prompted = ImagePlan(distribution=source.distribution)
    answers(source.key)
    choosers.DISTRIBUTION_CHOOSERS[source.distribution](prompted)
    preselected = ImagePlan()
    choosers.preselect(preselected, source)
    assert preselected == prompted


def test_a_profile_for_another_command_is_refused_by_guided():
    other = next(name for name in profiles.names() if name not in GUIDED_PROFILES)
    with pytest.raises(LimError, match="not guided"):
        wizard.guided_profile(other)


class TestCliRegistration:
    def test_guided_command_registered(self):
        command = cli.COMMANDS["guided"]
        assert command.func is wizard.run_guided
        assert command.needs_root is True
