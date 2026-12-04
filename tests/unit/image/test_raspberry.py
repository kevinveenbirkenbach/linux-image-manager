import hashlib
import shlex

import pytest

from lim.core.device import Device
from lim.core.errors import LimError
from lim.image import raspberry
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


class TestChangePasswords:
    def test_quoted_password_reaches_chpasswd_for_user_and_root(
        self, tmp_path, answers, fake_runner
    ):
        answers("it's secret", "it's secret")
        raspberry._change_passwords(tmp_path, "administrator")
        script = next(text for _, cmd, text in fake_runner.calls if cmd[0] == "chroot" and text)
        line = next(line for line in script.splitlines() if "chpasswd" in line)
        assert shlex.split(line) == [
            "printf",
            "%s\\n",
            "administrator:it's secret",
            "root:it's secret",
            "|",
            "chpasswd",
        ]

    def test_empty_password_skips_the_change(self, tmp_path, answers, fake_runner):
        answers("")
        raspberry._change_passwords(tmp_path, "administrator")
        assert fake_runner.calls == []


class TestUsersAndKeys:
    def test_encrypted_system_without_a_key_stops_before_the_target_is_touched(
        self, session, answers, fake_runner, tmp_path
    ):
        fstab = tmp_path / "etc/fstab"
        fstab.parent.mkdir(parents=True)
        fstab.write_text("/dev/mmcblk0p1 /boot vfat defaults 0 0\n")
        answers("")
        with pytest.raises(LimError, match="public key"):
            raspberry.configure_raspberry_image(ImagePlan(encrypt_system=True), session)
        assert fake_runner.calls == []
        assert "/dev/mmcblk0p1" in fstab.read_text()


class TestRetroFlag:
    PINNED = "print('safe shutdown')\n"
    URL = "https://raw.example/SafeShutdown_gpi.py"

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

    def test_tampered_script_never_reaches_the_image(self, session, pinned, fake_runner):
        pinned.write_text("import os; os.system('reboot')\n")
        with pytest.raises(LimError, match="Verification failed"):
            retroflag.install_shutdown_script(session)
        assert not fake_runner.find("chroot")
