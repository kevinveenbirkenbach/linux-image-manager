import hashlib
import shutil
import tempfile
from pathlib import Path

import pytest

from lim.core.device import Device
from lim.core.errors import LimError
from lim.image import raspberry, setup
from lim.image.acquire import retroflag
from lim.image.plan import ImagePlan
from lim.image.session import ImageSession


@pytest.fixture
def session(tmp_path):
    session = ImageSession(Device("mmcblk0"))
    session.root_mount_path = tmp_path
    session.boot_partition_uuid = "BOOT-UUID"
    return session


class TestSeedBootUuid:
    def test_replaces_mmcblk_reference(self, tmp_path, session):
        fstab = tmp_path / "etc/fstab"
        fstab.parent.mkdir()
        fstab.write_text("/dev/mmcblk0p1  /boot  vfat  defaults  0  0\n")
        raspberry._seed_boot_uuid(session)
        assert fstab.read_text() == "UUID=BOOT-UUID  /boot  vfat  defaults  0  0\n"

    def test_skips_partuuid_based_images(self, tmp_path, session):
        fstab = tmp_path / "etc/fstab"
        fstab.parent.mkdir()
        content = "PARTUUID=6c586e13-01  /boot  vfat  defaults  0  0\n"
        fstab.write_text(content)
        raspberry._seed_boot_uuid(session)
        assert fstab.read_text() == content


class TestEnsureImageMounted:
    def test_reads_uuids_when_boot_already_mounted(self, fake_runner):
        session = ImageSession(Device("sda"))
        fake_runner.outputs["mount"] = "/dev/sda1 on /tmp/x/boot type vfat (rw)"
        fake_runner.outputs["/dev/sda1 -s UUID"] = "boot-uuid"
        fake_runner.outputs["/dev/sda2 -s UUID"] = "root-uuid"
        fake_runner.outputs["-s TYPE"] = "crypto_LUKS"

        raspberry._ensure_image_mounted(session)

        assert session.boot_partition_uuid == "boot-uuid"
        assert session.root_partition_uuid == "root-uuid"
        assert session.root_mapper_name == "linux-image-manager-root-uuid"
        assert session.root_mapper_path == "/dev/mapper/linux-image-manager-root-uuid"

    def test_plain_root_keeps_partition_as_mapper(self, fake_runner):
        session = ImageSession(Device("sda"))
        fake_runner.outputs["mount"] = "/dev/sda1 on /tmp/x/boot type vfat (rw)"
        fake_runner.outputs["-s UUID"] = "uuid-7"
        fake_runner.outputs["-s TYPE"] = "ext4"

        raspberry._ensure_image_mounted(session)

        assert session.root_mapper_name is None
        assert session.root_mapper_path == "/dev/sda2"

    def test_mounts_when_nothing_is_mounted(self, fake_runner, tmp_path):
        session = ImageSession(Device("sda"))
        session.boot_mount_path = tmp_path / "boot"
        session.root_mount_path = tmp_path / "root"
        fake_runner.outputs["-s TYPE"] = "ext4"
        fake_runner.outputs["/dev/sda1 -s UUID"] = "boot-uuid"
        fake_runner.outputs["/dev/sda2 -s UUID"] = "root-uuid"

        raspberry._ensure_image_mounted(session)

        assert len(fake_runner.find("mount", "-v")) == 2
        assert session.boot_partition_uuid == "boot-uuid"
        assert session.root_partition_uuid == "root-uuid"


class TestUpdateSystem:
    def test_debian_upgrade_keeps_local_config_without_prompting(
        self, tmp_path, answers, fake_runner
    ):
        answers("y")
        raspberry._update_system(ImagePlan(distribution="raspios"), tmp_path)
        steps = [cmd[4:] for cmd in fake_runner.commands() if cmd[0] == "chroot"]
        assert steps[0] == ["apt-get", "update"]
        assert steps[1][:3] == ["DEBIAN_FRONTEND=noninteractive", "apt-get", "-y"]
        assert steps[1][-1] == "upgrade"
        assert "Dpkg::Options::=--force-confold" in steps[1]


class TestChangePasswords:
    def test_quoted_password_reaches_chpasswd_for_user_and_root(
        self, tmp_path, answers, fake_runner
    ):
        answers("it's secret", "it's secret")
        raspberry._change_passwords(tmp_path, "administrator")
        passwords = [text for _, cmd, text in fake_runner.calls if cmd[-1] == "chpasswd"]
        assert passwords == ["administrator:it's secret\nroot:it's secret\n"]
        assert not any("secret" in " ".join(cmd) for cmd in fake_runner.commands())

    def test_empty_password_skips_the_change(self, tmp_path, answers, fake_runner):
        answers("")
        raspberry._change_passwords(tmp_path, "administrator")
        assert fake_runner.calls == []


class TestUsersAndKeys:
    def test_encrypted_system_without_a_key_stops_before_the_device_is_written(
        self, answers, fake_runner, monkeypatch
    ):
        def chosen(plan):
            plan.raspberry_pi_version = "4"
            plan.encrypt_system = True

        monkeypatch.setattr(setup.system, "is_root", lambda: True)
        monkeypatch.setattr(setup.cache, "prepare_image_folder", lambda _plan: None)
        monkeypatch.setattr(setup, "_select_unmounted_device", lambda: Device("sda"))
        monkeypatch.setattr(setup, "_choose_and_verify_image", chosen)
        answers("")
        with pytest.raises(LimError, match="public key"):
            setup.run_setup()
        assert fake_runner.calls == []

    def test_symlinked_hostname_never_reaches_the_build_host(self, tmp_path, answers):
        (tmp_path / "etc").mkdir()
        (tmp_path / "etc/hostname").symlink_to("/etc/hostname")
        answers("evil")
        with pytest.raises(LimError, match="symlink"):
            raspberry._configure_hostname(tmp_path)

    def test_symlinked_home_is_refused_before_any_rename(self, tmp_path, fake_runner):
        (tmp_path / "home").symlink_to("/home")
        with pytest.raises(LimError, match="symlink"):
            raspberry._select_target_user(tmp_path)
        assert fake_runner.calls == []


@pytest.mark.usefixtures("fake_runner")
class TestEncryptionPath:
    def _script_setup(self, image, tmp_path, monkeypatch):
        steps = {"download": [], "transfer": [], "configure": []}
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
        monkeypatch.setattr(setup.system, "is_root", lambda: True)
        monkeypatch.setattr(setup.cache, "prepare_image_folder", lambda _plan: None)
        monkeypatch.setattr(setup, "_select_unmounted_device", lambda: Device("sda"))
        monkeypatch.setattr(
            setup.choosers, "choose_linux_image", lambda plan: plan.__dict__.update(image)
        )
        monkeypatch.setattr(
            setup.transfer, "download_image", lambda plan, **_k: steps["download"].append(plan)
        )
        monkeypatch.setattr(setup.verify, "confirm_unverified", lambda _plan: None)
        monkeypatch.setattr(setup.verify, "verify_image", lambda _plan: None)
        monkeypatch.setattr(setup, "ask_public_key", lambda **_k: "id.pub")
        monkeypatch.setattr(
            setup.transfer, "transfer_image", lambda plan, _s: steps["transfer"].append(plan)
        )
        monkeypatch.setattr(
            setup, "configure_raspberry_image", lambda plan, *_a: steps["configure"].append(plan)
        )
        return steps

    @pytest.fixture
    def script(self, tmp_path, monkeypatch):
        return lambda image: self._script_setup(image, tmp_path, monkeypatch)

    @pytest.mark.parametrize(
        ("distribution", "wizard_can_encrypt"),
        [("raspios", True), ("moode", True), ("torbox", False), ("manjaro", False)],
    )
    def test_encryption_without_a_configuration_path_is_refused_before_any_write(
        self, distribution, wizard_can_encrypt, script, answers
    ):
        steps = script({"distribution": distribution})
        answers("linux", "y", "y", "ext4", "y")
        with pytest.raises(LimError, match=distribution) as refusal:
            setup.run_setup()
        assert ("--type guided" in str(refusal.value)) is wizard_can_encrypt
        assert steps["transfer"] == []
        assert steps["download"] == []

    def test_skipped_transfer_onto_a_plain_root_refuses_encryption(
        self, tmp_path, answers, fake_runner, monkeypatch
    ):
        fake_runner.outputs["-s TYPE"] = "ext4"
        image = {"distribution": "arch", "raspberry_pi_version": "4"}
        steps = self._script_setup(image, tmp_path, monkeypatch)
        answers("linux", "y", "N", "ext4", "N")
        with pytest.raises(LimError, match="not LUKS"):
            setup.run_setup()
        assert steps["configure"] == []

    def test_skipped_transfer_onto_a_luks_root_is_configured(
        self, tmp_path, answers, fake_runner, monkeypatch
    ):
        fake_runner.outputs["-s TYPE"] = "crypto_LUKS"
        image = {"distribution": "arch", "raspberry_pi_version": "4"}
        steps = self._script_setup(image, tmp_path, monkeypatch)
        answers("linux", "y", "N", "ext4", "N")
        setup.run_setup()
        assert [plan.encrypt_system for plan in steps["configure"]] == [True]

    def test_encryption_with_a_configuration_path_is_configured(
        self, tmp_path, answers, monkeypatch
    ):
        image = {"distribution": "arch", "raspberry_pi_version": "4"}
        steps = self._script_setup(image, tmp_path, monkeypatch)
        answers("linux", "y", "N", "ext4", "y")
        setup.run_setup()
        assert [plan.encrypt_system for plan in steps["configure"]] == [True]

    def test_unencrypted_image_without_a_configuration_path_is_still_written(
        self, tmp_path, answers, monkeypatch
    ):
        steps = self._script_setup({"distribution": "torbox"}, tmp_path, monkeypatch)
        answers("linux", "N", "ext4", "y")
        setup.run_setup()
        assert len(steps["transfer"]) == 1
        assert steps["configure"] == []


class TestRetroFlag:
    PINNED = "print('safe shutdown')\n"
    URL = "https://raw.example/SafeShutdown_gpi.py"

    @pytest.fixture(autouse=True)
    def rc_local(self, tmp_path):
        rc_local = tmp_path / "etc/rc.local"
        rc_local.parent.mkdir(exist_ok=True)
        shutil.copyfile(Path(__file__).parents[2] / "fixtures/rc.local", rc_local)
        return rc_local

    @pytest.fixture
    def pinned(self, tmp_path, session, monkeypatch):
        session.working_folder = tmp_path / "work"
        session.working_folder.mkdir()
        digest = hashlib.sha256(self.PINNED.encode()).hexdigest()
        monkeypatch.setattr(
            retroflag.catalog,
            "retroflag_script",
            lambda: {"url": self.URL, "sha256": digest},
        )
        return session.working_folder / "SafeShutdown.py"

    def test_verified_script_is_copied_into_the_image(self, session, pinned, fake_runner):
        pinned.write_text(self.PINNED)
        retroflag.install_shutdown_script(session)
        assert fake_runner.find("wget", self.URL)
        target = session.root_mount_path / retroflag.TARGET.lstrip("/")
        assert fake_runner.find("install", str(pinned), str(target))

    def test_script_content_never_reaches_a_shell(self, session, pinned, monkeypatch, fake_runner):
        content = "print('safe shutdown')\nLIM_RETROFLAG_EOF\ntouch /build-host-marker\n"
        pinned.write_text(content)
        digest = hashlib.sha256(content.encode()).hexdigest()
        monkeypatch.setattr(
            retroflag.catalog, "retroflag_script", lambda: {"url": self.URL, "sha256": digest}
        )
        retroflag.install_shutdown_script(session)
        shell_input = "".join(text for _, _, text in fake_runner.calls if text)
        assert "build-host-marker" not in shell_input

    def test_shutdown_script_starts_once_before_exit(self, session, pinned, rc_local, fake_runner):
        pinned.write_text(self.PINNED)
        retroflag.install_shutdown_script(session)
        retroflag.install_shutdown_script(session)
        lines = rc_local.read_text().splitlines()
        assert lines.count(retroflag.RC_LINE) == 1
        assert lines.index(retroflag.RC_LINE) == lines.index("exit 0") - 1
        assert len(fake_runner.find("chroot", "apt-get", "install", "python3-gpiozero")) == 2

    @pytest.mark.usefixtures("fake_runner")
    def test_missing_rc_local_stops_with_a_clear_error(self, session, pinned, rc_local):
        pinned.write_text(self.PINNED)
        rc_local.unlink()
        with pytest.raises(LimError, match=r"rc\.local is missing"):
            retroflag.install_shutdown_script(session)

    @pytest.mark.usefixtures("fake_runner")
    def test_symlinked_rc_local_is_refused(self, session, pinned, rc_local):
        pinned.write_text(self.PINNED)
        rc_local.unlink()
        rc_local.symlink_to("/etc/rc.local")
        with pytest.raises(LimError, match="symlink"):
            retroflag.install_shutdown_script(session)

    def test_tampered_script_never_reaches_the_image(self, session, pinned, fake_runner):
        pinned.write_text("import os; os.system('reboot')\n")
        with pytest.raises(LimError, match="Verification failed"):
            retroflag.install_shutdown_script(session)
        assert not fake_runner.find("chroot")
