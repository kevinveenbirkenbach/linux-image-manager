import tempfile

import pytest

from lim.core.device import Device
from lim.core.errors import LimError
from lim.image import setup
from lim.image.security.tang.options import NO_TANG


@pytest.mark.usefixtures("fake_runner")
class TestEncryptionPath:
    def _script_setup(self, image, tmp_path, monkeypatch):
        steps = {"download": [], "transfer": [], "configure": []}
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
        monkeypatch.setattr(setup.system, "is_root", lambda: True)
        monkeypatch.setattr(setup.cache, "prepare_image_folder", lambda _plan: None)
        monkeypatch.setattr(setup.device_module, "select_unmounted_device", lambda: Device("sda"))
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
        answers("sda", "linux", "y", "y", "ext4", "y")
        with pytest.raises(LimError, match=distribution) as refusal:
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
        answers("sda", "linux", "y", "N", "ext4", "N")
        with pytest.raises(LimError, match="not LUKS"):
            setup.run_setup(NO_TANG)
        assert steps["configure"] == []

    def test_skipped_transfer_onto_a_luks_root_is_configured(
        self, tmp_path, answers, fake_runner, monkeypatch
    ):
        fake_runner.outputs["-s TYPE"] = "crypto_LUKS"
        image = {"distribution": "arch", "raspberry_pi_version": "4"}
        steps = self._script_setup(image, tmp_path, monkeypatch)
        answers("sda", "linux", "y", "N", "ext4", "N")
        setup.run_setup(NO_TANG)
        assert [plan.encrypt_system for plan in steps["configure"]] == [True]

    def test_a_disk_swapped_before_a_skipped_transfer_is_not_configured(
        self, script, answers, fake_runner
    ):
        def swap_the_disk() -> str:
            fake_runner.swapped.add("/dev/sda")
            return "N"

        steps = script({"distribution": "arch", "raspberry_pi_version": "4"})
        answers("sda", "linux", "N", "ext4", swap_the_disk)
        with pytest.raises(LimError, match="/dev/sda is no longer the disk you confirmed"):
            setup.run_setup(NO_TANG)
        assert steps["configure"] == []

    def test_encryption_with_a_configuration_path_is_configured(
        self, tmp_path, answers, monkeypatch
    ):
        image = {"distribution": "arch", "raspberry_pi_version": "4"}
        steps = self._script_setup(image, tmp_path, monkeypatch)
        answers("sda", "linux", "y", "N", "ext4", "y")
        setup.run_setup(NO_TANG)
        assert [plan.encrypt_system for plan in steps["configure"]] == [True]

    def test_unencrypted_image_without_a_configuration_path_is_still_written(
        self, tmp_path, answers, monkeypatch
    ):
        steps = self._script_setup({"distribution": "torbox"}, tmp_path, monkeypatch)
        answers("sda", "linux", "N", "ext4", "y")
        setup.run_setup(NO_TANG)
        assert len(steps["transfer"]) == 1
        assert steps["configure"] == []

    def test_image_plans_the_erase(self, tmp_path, answers, planned, monkeypatch):
        self._script_setup({"distribution": "torbox"}, tmp_path, monkeypatch)
        answers("linux", "N", "ext4", "y")
        setup.run_setup(NO_TANG)
        assert planned == [(Device("sda"), setup.write_plan.ERASES_DEVICE)]
