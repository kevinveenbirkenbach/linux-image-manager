import hashlib

import pytest

from lim.core.errors import LimError
from lim.image.acquire import verify
from lim.image.plan import ImagePlan

CONTENT = b"fake image content"
FINGERPRINT = "68B3537F39A313B3E574D06777193F152BDBE6A6"
OTHER_FINGERPRINT = "0000000000000000000000000000000000000000"


def _validsig(fingerprint: str) -> str:
    return f"[GNUPG:] VALIDSIG {fingerprint} 2026-08-05 1785934511 0 4 0 1 10 00 {fingerprint}"


@pytest.fixture
def image(tmp_path):
    path = tmp_path / "image.img"
    path.write_bytes(CONTENT)
    return path


@pytest.fixture
def plan(tmp_path, image):
    plan = ImagePlan(base_download_url="http://example.org/", image_name=image.name)
    plan.image_folder = tmp_path
    return plan


@pytest.mark.parametrize("algorithm", ["sha256", "sha512"])
def test_matching_checksum_passes(image, algorithm):
    checksum = hashlib.new(algorithm, CONTENT).hexdigest()
    verify.verify_checksum(image, checksum)


def test_uppercase_checksum_passes(image):
    checksum = hashlib.sha256(CONTENT).hexdigest().upper()
    verify.verify_checksum(image, checksum)


def test_wrong_checksum_raises(image):
    checksum = hashlib.sha256(b"other content").hexdigest()
    with pytest.raises(LimError, match="Verification failed"):
        verify.verify_checksum(image, checksum)


@pytest.mark.parametrize("algorithm", ["md5", "sha1"])
def test_weak_checksum_is_refused_even_when_matching(image, algorithm):
    checksum = hashlib.new(algorithm, CONTENT).hexdigest()
    with pytest.raises(LimError, match="too weak"):
        verify.verify_checksum(image, checksum)


def test_unrecognized_digest_length_raises(image):
    with pytest.raises(LimError):
        verify.verify_checksum(image, "abc123")


class TestVerifySignature:
    def test_pinned_signer_passes(self, tmp_path, image, fake_runner):
        fake_runner.success_by_fragment["--list-keys"] = True
        fake_runner.outputs["--status-fd"] = _validsig(FINGERPRINT)
        verify.verify_signature("http://example.org/image.img", image, tmp_path, FINGERPRINT)
        assert fake_runner.find("wget", "http://example.org/image.img.sig")
        assert not fake_runner.find("--recv-keys")

    def test_bad_signature_raises(self, tmp_path, image, fake_runner):
        fake_runner.success_by_fragment["--list-keys"] = True
        fake_runner.outputs["--status-fd"] = f"[GNUPG:] BADSIG 77193F152BDBE6A6 {FINGERPRINT}"
        with pytest.raises(LimError, match="Signature verification failed"):
            verify.verify_signature("http://example.org/image.img", image, tmp_path, FINGERPRINT)

    def test_valid_signature_of_unpinned_key_raises(self, tmp_path, image, fake_runner):
        fake_runner.success_by_fragment["--list-keys"] = True
        fake_runner.outputs["--status-fd"] = _validsig(OTHER_FINGERPRINT)
        with pytest.raises(LimError, match="Signature verification failed"):
            verify.verify_signature("http://example.org/image.img", image, tmp_path, FINGERPRINT)

    def test_missing_signature_raises(self, tmp_path, image, fake_runner):
        fake_runner.failures.add("image.img.sig")
        with pytest.raises(LimError, match="No signature could be downloaded"):
            verify.verify_signature("http://example.org/image.img", image, tmp_path, FINGERPRINT)

    def test_only_the_pinned_key_is_imported(self, tmp_path, image, fake_runner):
        fake_runner.outputs["--status-fd"] = (
            f"[GNUPG:] NO_PUBKEY {OTHER_FINGERPRINT[-16:]}\n{_validsig(FINGERPRINT)}"
        )
        verify.verify_signature("http://example.org/image.img", image, tmp_path, FINGERPRINT)
        imports = fake_runner.find("--recv-keys")
        assert imports == [["gpg", "--keyserver", verify.KEYSERVER, "--recv-keys", FINGERPRINT]]


class TestVerifyImage:
    def test_strong_pinned_digest_is_enforced(self, plan):
        plan.image_checksum = hashlib.sha256(b"other content").hexdigest()
        with pytest.raises(LimError, match="Verification failed"):
            verify.verify_image(plan)

    def test_strong_pinned_digest_passes(self, plan):
        plan.image_checksum = hashlib.sha256(CONTENT).hexdigest()
        verify.verify_image(plan)

    def test_pinned_fingerprint_runs_signature_check(self, plan, fake_runner):
        plan.signing_key_fingerprint = FINGERPRINT
        fake_runner.outputs["--status-fd"] = _validsig(OTHER_FINGERPRINT)
        with pytest.raises(LimError, match="Signature verification failed"):
            verify.verify_image(plan)

    def test_missing_anchor_aborts_without_waiver(self, plan, fake_runner):
        with pytest.raises(LimError, match="no trusted digest or signature"):
            verify.verify_image(plan)
        assert fake_runner.calls == []

    @pytest.mark.parametrize("algorithm", ["md5", "sha1"])
    def test_weak_anchor_aborts_without_waiver(self, plan, algorithm):
        plan.image_checksum = hashlib.new(algorithm, CONTENT).hexdigest()
        with pytest.raises(LimError, match="no trusted digest or signature"):
            verify.verify_image(plan)

    def test_waived_image_is_not_checked(self, plan, fake_runner):
        plan.verification_waived = True
        verify.verify_image(plan)
        assert fake_runner.calls == []


class TestConfirmUnverified:
    def test_anchored_plan_asks_nothing(self, plan):
        plan.image_checksum = hashlib.sha256(CONTENT).hexdigest()
        verify.confirm_unverified(plan)
        assert plan.verification_waived is False

    @pytest.mark.parametrize("answer", ["", "n", "yes"])
    def test_default_answer_aborts(self, plan, answers, answer):
        answers(answer)
        with pytest.raises(LimError, match="cannot be verified"):
            verify.confirm_unverified(plan)
        assert plan.verification_waived is False

    @pytest.mark.parametrize("algorithm", ["md5", "sha1"])
    def test_weak_digest_needs_confirmation(self, plan, answers, algorithm):
        plan.image_checksum = hashlib.new(algorithm, CONTENT).hexdigest()
        answers("")
        with pytest.raises(LimError, match="cannot be verified"):
            verify.confirm_unverified(plan)

    def test_explicit_yes_waives_verification(self, plan, answers):
        answers("y")
        verify.confirm_unverified(plan)
        assert plan.verification_waived is True
