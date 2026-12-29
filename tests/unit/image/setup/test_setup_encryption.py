import tempfile

import pytest

from lim.core.device import Device, PluggedDisk
from lim.core.errors import LimError
from lim.image import setup
from lim.image.acquire import transfer
from lim.image.plan import ImagePlan, SystemAnswers
from lim.image.security.tang.options import NO_TANG
from lim.image.session import ImageSession

PHRASE = "horse"
SYSTEM = SystemAnswers(
    public_key_path="id.pub",
    rename_user=False,
    sudo_rights=False,
    password="",
    hostname="pi",
    update=False,
    retroflag=False,
)


@pytest.mark.usefixtures("fake_runner")
class TestEncryptionPath:
    def _script_setup(self, image, tmp_path, monkeypatch):
        steps = {"download": [], "transfer": [], "configure": []}
        monkeypatch.setattr(Device, "optimal_blocksize", property(lambda _self: "4096"))
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
        monkeypatch.setattr(setup.system, "is_root", lambda: True)
        monkeypatch.setattr(setup.cache, "prepare_image_folder", lambda _plan: None)
        monkeypatch.setattr(setup.device_module, "select_unmounted_device", lambda: Device("sda"))
        monkeypatch.setattr(
            setup.choosers,
            "choose_linux_image",
            lambda plan: plan.__dict__.update({"image_name": "pinned.img.xz", **image}),
        )
        monkeypatch.setattr(
            setup.transfer, "download_image", lambda plan, **_k: steps["download"].append(plan)
        )
        monkeypatch.setattr(setup.verify, "confirm_unverified", lambda _plan: None)
        monkeypatch.setattr(setup.verify, "verify_image", lambda _plan: None)
        monkeypatch.setattr(setup, "ask_about_the_system", lambda _plan, **_k: SYSTEM)
        monkeypatch.setattr(
            setup.transfer, "transfer_image", lambda _p, session: steps["transfer"].append(session)
        )
        monkeypatch.setattr(
            setup, "configure_raspberry_image", lambda plan, *_a: steps["configure"].append(plan)
        )
        return steps

    @pytest.fixture
    def script(self, tmp_path, monkeypatch):
        return lambda image: self._script_setup(image, tmp_path, monkeypatch)

    @pytest.mark.parametrize(
        ("image", "wizard_can_encrypt"),
        [
            ({"distribution": "raspios"}, True),
            ({"distribution": "moode"}, True),
            ({"distribution": "torbox"}, False),
            ({"distribution": "manjaro"}, False),
            ({"distribution": "retropie", "raspberry_pi_version": "4"}, False),
        ],
    )
    def test_encryption_without_a_configuration_path_is_refused_before_any_write(
        self, image, wizard_can_encrypt, script, answers
    ):
        steps = script(image)
        answers("sda", "linux", "y", "y", "y", "ext4")
        with pytest.raises(LimError, match=image["distribution"]) as refusal:
            setup.run_setup(NO_TANG)
        assert ("--type guided" in str(refusal.value)) is wizard_can_encrypt
        assert steps["transfer"] == []
        assert steps["download"] == []

    def test_skipped_transfer_onto_a_plain_root_refuses_encryption(
        self, tmp_path, answers, fake_runner, monkeypatch
    ):
        fake_runner.outputs["-s TYPE"] = "ext4"
        image = {"distribution": "arch", "raspberry_pi_version": "4"}
        steps = self._script_setup(image, tmp_path, monkeypatch)
        answers("sda", "linux", "y", "N", "N", "ext4")
        with pytest.raises(LimError, match="not LUKS"):
            setup.run_setup(NO_TANG)
        assert steps["configure"] == steps["download"] == []

    def test_skipped_transfer_onto_a_luks_root_is_configured(
        self, tmp_path, answers, fake_runner, monkeypatch
    ):
        fake_runner.outputs["-s TYPE"] = "crypto_LUKS"
        image = {"distribution": "arch", "raspberry_pi_version": "4"}
        steps = self._script_setup(image, tmp_path, monkeypatch)
        answers("sda", "linux", "y", "N", "N", "ext4")
        setup.run_setup(NO_TANG)
        assert [plan.encrypt_system for plan in steps["configure"]] == [True]

    def test_a_disk_swapped_before_a_skipped_transfer_is_not_configured(
        self, script, answers, fake_runner
    ):
        def swap_the_disk() -> str:
            fake_runner.swapped.add("/dev/sda")
            return "N"

        steps = script({"distribution": "arch", "raspberry_pi_version": "4"})
        answers("sda", "linux", "N", swap_the_disk, "ext4")
        with pytest.raises(LimError, match="/dev/sda is no longer the disk you confirmed"):
            setup.run_setup(NO_TANG)
        assert steps["configure"] == []

    def test_encryption_with_a_configuration_path_is_configured(
        self, tmp_path, answers, monkeypatch
    ):
        image = {"distribution": "arch", "raspberry_pi_version": "4"}
        steps = self._script_setup(image, tmp_path, monkeypatch)
        answers("sda", "linux", "y", "N", "y", "ext4", "horse", "house", "horse", "horse", "N", "N")
        setup.run_setup(NO_TANG)
        assert [plan.encrypt_system for plan in steps["configure"]] == [True]
        assert [session.luks_passphrase for session in steps["transfer"]] == ["horse"]

    def test_a_missing_file_system_is_asked_again_before_the_disk_is_erased(
        self, tmp_path, answers, monkeypatch
    ):
        image = {"distribution": "arch", "raspberry_pi_version": "4"}
        steps = self._script_setup(image, tmp_path, monkeypatch)
        answers("sda", "linux", "N", "N", "", "none", "btrfs")
        setup.run_setup(NO_TANG)
        assert [plan.root_filesystem for plan in steps["configure"]] == ["btrfs"]

    def test_a_machine_that_cannot_run_the_image_is_told_before_the_download(
        self, script, answers, monkeypatch
    ):
        def refuse(architecture: str) -> None:
            raise LimError(f"install qemu for {architecture}")

        monkeypatch.setattr(setup.crossarch, "ensure_ready", refuse)
        chosen = {"distribution": "arch", "raspberry_pi_version": "4", "architecture": "aarch64"}
        steps = script(chosen)
        answers("sda", "linux", "N")
        with pytest.raises(LimError, match="qemu for aarch64"):
            setup.run_setup(NO_TANG)
        assert steps["download"] == steps["transfer"] == []

    def test_a_missing_file_system_tool_is_named_before_the_disk_is_erased(
        self, script, answers, monkeypatch
    ):
        def refuse_btrfs(*names: str) -> None:
            if "mkfs.btrfs" in names:
                raise LimError("mkfs.btrfs is missing")

        monkeypatch.setattr(setup.system, "require_tools", refuse_btrfs)
        steps = script({"distribution": "arch", "raspberry_pi_version": "4"})
        answers("sda", "linux", "N", "y", "btrfs", "N", "N")
        with pytest.raises(LimError, match=r"mkfs\.btrfs is missing"):
            setup.run_setup(NO_TANG)
        assert steps["transfer"] == []

    def test_a_missing_tool_is_named_before_the_download(self, script, answers, monkeypatch):
        def refuse(*_names: str) -> None:
            raise LimError("cryptsetup is missing")

        monkeypatch.setattr(setup.system, "require_tools", refuse)
        steps = script({"distribution": "arch", "raspberry_pi_version": "4"})
        answers("sda", "linux", "y", "N", "y", "ext4")
        with pytest.raises(LimError, match="cryptsetup is missing"):
            setup.run_setup(NO_TANG)
        assert steps["download"] == []

    def test_a_failed_transfer_is_cleaned_up(self, script, answers, monkeypatch):
        def fail(*_step) -> None:
            raise LimError("the stick broke")

        def clean_up(session) -> None:
            cleaned.append(session)

        cleaned = []
        script({"distribution": "torbox"})
        monkeypatch.setattr(setup.transfer, "transfer_image", fail)
        monkeypatch.setattr(setup.ImageSession, "destructor", clean_up)
        answers("sda", "linux", "N", "y", "ext4", "N", "N")
        with pytest.raises(LimError, match="the stick broke"):
            setup.run_setup(NO_TANG)
        assert len(cleaned) == 1

    def test_unencrypted_image_without_a_configuration_path_is_still_written(
        self, tmp_path, answers, monkeypatch
    ):
        steps = self._script_setup({"distribution": "torbox"}, tmp_path, monkeypatch)
        answers("sda", "linux", "N", "y", "ext4", "N", "N")
        setup.run_setup(NO_TANG)
        assert len(steps["transfer"]) == 1
        assert steps["configure"] == []

    def test_image_plans_the_erase(self, tmp_path, answers, planned, monkeypatch):
        self._script_setup({"distribution": "torbox"}, tmp_path, monkeypatch)
        answers("linux", "N", "y", "ext4", "N", "N")
        setup.run_setup(NO_TANG)
        assert planned == [(Device("sda"), setup.write_plan.ERASES_DEVICE)]


@pytest.mark.parametrize("image", ["arch.tar.gz", "raspios.img.xz"])
@pytest.mark.parametrize("cost", ["64000", None])
def test_cryptsetup_gets_the_memory_cost_of_the_image(tmp_path, fake_runner, image, cost):
    fake_runner.outputs = {"losetup -Pf": "/dev/loop9", "-s TYPE": "crypto_LUKS", "-s UUID": "U"}
    session = ImageSession(PluggedDisk("sda", "plugged"))
    session.luks_passphrase = PHRASE
    session.working_folder = tmp_path
    session.boot_mount_path = tmp_path / "boot"
    session.root_mount_path = tmp_path / "root"
    session.boot_mount_path.mkdir()
    (session.root_mount_path / "boot").mkdir(parents=True)
    plan = ImagePlan(
        distribution=image.split(".")[0],
        image_name=image,
        image_folder=tmp_path,
        root_filesystem="ext4",
        encrypt_system=True,
        luks_memory_cost=cost,
    )
    transfer.transfer_image(plan, session)
    (luks_format,) = [command for command in fake_runner.commands() if "luksFormat" in command]
    asked = [] if cost is None else ["--pbkdf-memory", cost]
    assert luks_format[luks_format.index("-i") + 2 :] == [*asked, "/dev/sda2"]
