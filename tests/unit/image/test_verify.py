import hashlib

import pytest

from lim.core.errors import LimError
from lim.image.acquire import verify
from lim.image.plan import ImagePlan

CONTENT = b"fake image content"
FINGERPRINT = "68B3537F39A313B3E574D06777193F152BDBE6A6"
OTHER_FINGERPRINT = "0000000000000000000000000000000000000000"
FLOOR = 1785934511
URL = "http://example.org/image.img"
DETACHED = (
    "# off=0 ctb=89 tag=2 hlen=3 plen=307\n:signature packet: algo 1, keyid 77193F152BDBE6A6\n"
)


def _validsig(fingerprint: str, timestamp: int) -> str:
    return f"[GNUPG:] VALIDSIG {fingerprint} 2026-08-05 {timestamp} 0 4 0 1 10 00 {fingerprint}"


def _good(fingerprint: str, timestamp: int) -> str:
    return f"[GNUPG:] GOODSIG {fingerprint[-16:]} builder\n{_validsig(fingerprint, timestamp)}"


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
    @pytest.fixture(autouse=True)
    def detached(self, fake_runner):
        fake_runner.outputs["--list-packets"] = DETACHED

    def test_pinned_signer_passes(self, tmp_path, image, fake_runner):
        fake_runner.outputs["--status-fd"] = _good(FINGERPRINT, FLOOR)
        verify.verify_signature(URL, image, tmp_path, FINGERPRINT, FLOOR)
        assert fake_runner.find("wget", f"{URL}.sig")

    def test_unreachable_keyserver_stops_instead_of_trusting_a_stale_key(
        self, tmp_path, image, fake_runner
    ):
        fake_runner.failures.add("--recv-keys")
        fake_runner.outputs["--status-fd"] = _good(FINGERPRINT, FLOOR)
        with pytest.raises(LimError, match="Fetching the pinned key"):
            verify.verify_signature(URL, image, tmp_path, FINGERPRINT, FLOOR)
        assert not fake_runner.find("--verify")

    def test_bad_signature_raises(self, tmp_path, image, fake_runner):
        fake_runner.outputs["--status-fd"] = f"[GNUPG:] BADSIG 77193F152BDBE6A6 {FINGERPRINT}"
        with pytest.raises(LimError, match="BADSIG"):
            verify.verify_signature(URL, image, tmp_path, FINGERPRINT, FLOOR)

    def test_valid_signature_of_unpinned_key_raises(self, tmp_path, image, fake_runner):
        fake_runner.outputs["--status-fd"] = _good(OTHER_FINGERPRINT, FLOOR)
        with pytest.raises(LimError, match="no valid signature of the pinned key"):
            verify.verify_signature(URL, image, tmp_path, FINGERPRINT, FLOOR)

    @pytest.mark.parametrize("key_state", ["REVKEYSIG", "EXPKEYSIG", "EXPSIG"])
    def test_revoked_or_expired_pinned_key_raises(self, tmp_path, image, fake_runner, key_state):
        fake_runner.outputs["--status-fd"] = (
            f"[GNUPG:] {key_state} {FINGERPRINT[-16:]} builder\n{_validsig(FINGERPRINT, FLOOR)}"
        )
        with pytest.raises(LimError, match=key_state):
            verify.verify_signature(URL, image, tmp_path, FINGERPRINT, FLOOR)

    def test_signature_older_than_floor_raises(self, tmp_path, image, fake_runner):
        fake_runner.outputs["--status-fd"] = _good(FINGERPRINT, FLOOR - 1)
        with pytest.raises(LimError, match="predates the pinned floor"):
            verify.verify_signature(URL, image, tmp_path, FINGERPRINT, FLOOR)

    def test_validsig_without_goodsig_raises(self, tmp_path, image, fake_runner):
        fake_runner.outputs["--status-fd"] = _validsig(FINGERPRINT, FLOOR)
        with pytest.raises(LimError, match="no good signature"):
            verify.verify_signature(URL, image, tmp_path, FINGERPRINT, FLOOR)

    def test_signature_with_embedded_data_raises_before_gpg_verifies(
        self, tmp_path, image, fake_runner
    ):
        fake_runner.outputs["--list-packets"] = f"{DETACHED}:literal data packet:\n\tmode b\n"
        fake_runner.outputs["--status-fd"] = _good(FINGERPRINT, FLOOR)
        with pytest.raises(LimError, match="no detached signature"):
            verify.verify_signature(URL, image, tmp_path, FINGERPRINT, FLOOR)
        assert not fake_runner.find("--verify")

    def test_missing_signature_raises(self, tmp_path, image, fake_runner):
        fake_runner.failures.add("image.img.sig")
        with pytest.raises(LimError, match="No signature could be downloaded"):
            verify.verify_signature(URL, image, tmp_path, FINGERPRINT, FLOOR)

    def test_only_the_pinned_key_is_imported(self, tmp_path, image, fake_runner):
        fake_runner.outputs["--status-fd"] = _good(FINGERPRINT, FLOOR)
        verify.verify_signature(URL, image, tmp_path, FINGERPRINT, FLOOR)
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
        plan.signature_not_before = FLOOR
        fake_runner.outputs["--status-fd"] = _good(OTHER_FINGERPRINT, FLOOR)
        with pytest.raises(LimError, match="Signature verification failed"):
            verify.verify_image(plan)

    def test_pinned_fingerprint_without_floor_aborts(self, plan, fake_runner):
        plan.signing_key_fingerprint = FINGERPRINT
        with pytest.raises(LimError, match="signature_not_before"):
            verify.verify_image(plan)
        assert fake_runner.calls == []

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
