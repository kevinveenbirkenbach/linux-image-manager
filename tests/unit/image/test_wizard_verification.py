import hashlib

import pytest

from lim.core.device import Device
from lim.core.errors import LimError
from lim.image import wizard
from lim.image.acquire import transfer
from lim.image.plan import ImagePlan
from lim.image.session import ImageSession


class TestGuidedImageVerification:
    def _answers(self, tmp_path):
        return wizard._Answers("root", Device("sda"), tmp_path / "id.pub", "box", "pi", "")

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
            wizard._collect(ImagePlan(encrypt_system=True, tor_unlock=True))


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
