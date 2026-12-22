import hashlib
import tempfile
from types import SimpleNamespace

import pytest

from lim.core.device import Device, PluggedDisk
from lim.core.errors import LimError
from lim.image import wizard
from lim.image.acquire import transfer
from lim.image.plan import ImagePlan
from lim.image.session import ImageSession


class TestGuidedImageVerification:
    def _answers(self, tmp_path):
        return wizard._Answers(
            "root", Device("sda"), tmp_path / "id.pub", "box", "pi", "", replace_record=False
        )

    def _plan(self, tmp_path, checksum):
        image = tmp_path / "retropie.img.gz"
        image.write_bytes(b"substituted image")
        plan = ImagePlan(
            distribution="retropie",
            base_download_url="http://h/",
            image_name=image.name,
            image_checksum=checksum,
        )
        plan.image_folder = tmp_path
        return plan

    def test_pinned_digest_mismatch_aborts_before_transfer(
        self, tmp_path, fake_runner, monkeypatch
    ):
        transfers = []
        monkeypatch.setattr(transfer, "transfer_image", lambda *a, **_k: transfers.append(a))
        plan = self._plan(tmp_path, hashlib.sha256(b"pinned image").hexdigest())
        with pytest.raises(LimError, match="Verification failed"):
            wizard._execute(plan, self._answers(tmp_path))
        assert transfers == []

    def test_unanchored_image_without_waiver_aborts_before_transfer(
        self, tmp_path, fake_runner, monkeypatch
    ):
        transfers = []
        monkeypatch.setattr(transfer, "transfer_image", lambda *a, **_k: transfers.append(a))
        plan = self._plan(tmp_path, None)
        with pytest.raises(LimError, match="no trusted digest or signature"):
            wizard._execute(plan, self._answers(tmp_path))
        assert transfers == []

    def test_collect_aborts_when_unverifiable_image_is_not_confirmed(self, answers, monkeypatch):
        monkeypatch.setattr(
            wizard.choosers,
            "choose_linux_image",
            lambda plan: setattr(plan, "image_name", "raspios.img.xz"),
        )
        answers("y", "")
        with pytest.raises(LimError, match="cannot be verified"):
            wizard._collect(
                ImagePlan(encrypt_system=True, tor_unlock=True), None, auto_confirm=False
            )


class TestLoginPassword:
    def test_empty_password_is_refused(self, answers):
        answers("")
        with pytest.raises(LimError, match="login password is required"):
            wizard._ask_login_password("pi")

    def test_mismatching_repeat_is_refused(self, answers):
        answers("secret", "other")
        with pytest.raises(LimError, match="didn't match"):
            wizard._ask_login_password("pi")

    def test_confirmed_password_is_returned(self, answers):
        answers("secret", "secret")
        assert wizard._ask_login_password("pi") == "secret"


class TestRootFormat:
    @pytest.mark.parametrize(("filesystem", "flag"), [("btrfs", "-f"), ("ext4", "-F")])
    def test_force_flag_matches_filesystem(self, fake_runner, filesystem, flag):
        session = ImageSession(Device("sda"))
        transfer.format_root(ImagePlan(root_filesystem=filesystem), session)
        assert fake_runner.commands() == [[f"mkfs.{filesystem}", flag, session.root_mapper_path]]

    def test_unknown_filesystem_raises(self, fake_runner):
        with pytest.raises(LimError, match="isn't supported"):
            transfer.format_root(ImagePlan(root_filesystem="none"), ImageSession(Device("sda")))
        assert fake_runner.calls == []


@pytest.mark.parametrize("interactive", [True, False])
@pytest.mark.parametrize(
    "image",
    [
        {"distribution": "arch", "image_name": "arch.tar.gz"},
        {"distribution": "raspios", "image_name": "pi.img.xz", "encrypt_system": True},
        {"distribution": "torbox", "image_name": "torbox.img.xz"},
    ],
    ids=lambda image: image["distribution"],
)
def test_a_disk_swapped_since_its_confirmation_is_not_written(
    tmp_path, fake_runner, answers, image, interactive
):
    answers("y")
    fake_runner.outputs["losetup"] = "/dev/loop9"
    fake_runner.swapped.add("/dev/sda")
    plan = ImagePlan(**image)
    plan.image_folder = tmp_path
    session = ImageSession(PluggedDisk("sda", "plugged"))
    session.working_folder = tmp_path
    with pytest.raises(LimError, match="/dev/sda is no longer the disk you confirmed"):
        transfer.transfer_image(plan, session, interactive=interactive)
    assert {command[0] for command in fake_runner.find("/dev/sda")} == {"lsblk"}


@pytest.mark.usefixtures("fake_runner")
class TestInitramfsBackendGuard:
    def _script_wizard(self, image, tmp_path, answers, monkeypatch):
        pubkey = tmp_path / "id.pub"
        pubkey.write_text("ssh-ed25519 AAAA user@host\n")
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
        monkeypatch.setattr(
            wizard.choosers, "choose_linux_image", lambda plan: plan.__dict__.update(image)
        )
        monkeypatch.setattr(wizard.verify, "confirm_unverified", lambda _plan: None)
        monkeypatch.setattr(wizard, "_select_target", lambda: Device("sda"))
        monkeypatch.setattr(wizard.cache, "prepare_image_folder", lambda _plan: "root")
        monkeypatch.setattr(
            wizard.pwd, "getpwnam", lambda _user: SimpleNamespace(pw_dir=str(tmp_path))
        )
        monkeypatch.setattr(wizard.crossarch, "ensure_ready", lambda _architecture: None)
        answers("y", "box", "pi", "secret", "secret", str(pubkey))

    @pytest.mark.parametrize(
        "image",
        [{"distribution": "torbox"}, {"distribution": "android-x86"}, {"distribution": "manjaro"}],
    )
    def test_image_without_an_encrypted_boot_is_refused_before_the_device_is_written(
        self, image, tmp_path, answers, monkeypatch
    ):
        self._script_wizard(image, tmp_path, answers, monkeypatch)
        targets, transfers = [], []
        monkeypatch.setattr(wizard, "_select_target", lambda: targets.append("picked"))
        monkeypatch.setattr(transfer, "download_image", lambda *_a, **_k: None)
        monkeypatch.setattr(wizard.verify, "verify_image", lambda _plan: None)
        monkeypatch.setattr(transfer, "transfer_image", lambda *a, **_k: transfers.append(a))
        with pytest.raises(LimError, match=image["distribution"]):
            wizard.run_guided(None, auto_confirm=False)
        assert targets == []
        assert transfers == []

    @pytest.mark.parametrize(
        "image",
        [
            {"distribution": "raspios"},
            {"distribution": "arch", "raspberry_pi_version": "4"},
            {"distribution": "manjaro", "raspberry_pi_version": "4"},
        ],
    )
    def test_image_with_an_encrypted_boot_passes_the_guard(
        self, image, tmp_path, answers, monkeypatch
    ):
        self._script_wizard(image, tmp_path, answers, monkeypatch)
        collected = wizard._collect(
            ImagePlan(encrypt_system=True, tor_unlock=True), None, auto_confirm=False
        )
        assert collected.hostname == "box"
