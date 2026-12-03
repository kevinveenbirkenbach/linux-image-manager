import hashlib
from pathlib import Path

from lim.core import runner, ui
from lim.core.errors import LimError
from lim.image.plan import ImagePlan

ALGORITHM_BY_DIGEST_LENGTH = {
    64: "sha256",
    128: "sha512",
}
WEAK_ALGORITHM_BY_DIGEST_LENGTH = {
    32: "md5",
    40: "sha1",
}
KEYSERVER = "keyserver.ubuntu.com"
VALIDSIG_PREFIX = "[GNUPG:] VALIDSIG "


def verify_checksum(image_path: str | Path, checksum: str) -> None:
    weak_algorithm = WEAK_ALGORITHM_BY_DIGEST_LENGTH.get(len(checksum))
    if weak_algorithm is not None:
        raise LimError(
            f"Checksum '{checksum}' is {weak_algorithm}, which is too weak "
            "(expected sha256 or sha512)."
        )
    algorithm = ALGORITHM_BY_DIGEST_LENGTH.get(len(checksum))
    if algorithm is None:
        raise LimError(
            f"Checksum '{checksum}' has no recognized digest length (expected sha256 or sha512)."
        )
    ui.info(f"Checking {algorithm} checksum...")
    digest = hashlib.new(algorithm)
    with Path(image_path).open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    if digest.hexdigest() != checksum.lower():
        raise LimError("Verification failed. HINT: Force the download of the image.")
    ui.info(f"{algorithm} checksum verified.")


def _valid_signers(status: str) -> set[str]:
    signers = set()
    for line in status.splitlines():
        if line.startswith(VALIDSIG_PREFIX):
            fields = line.split()
            signers.update({fields[2].upper(), fields[-1].upper()})
    return signers


def verify_signature(
    download_url: str, image_path: str | Path, image_folder: Path, fingerprint: str
) -> None:
    signature_url = f"{download_url}.sig"
    signature_path = image_folder / (Path(str(image_path)).name + ".sig")
    ui.info(f"Downloading the image signature from {signature_url}...")
    runner.run(
        ["wget", "-q", "-O", str(signature_path), signature_url],
        error_msg=f"No signature could be downloaded from {signature_url}. Verification failed.",
    )
    if runner.succeeds(["gpg", "--list-keys", fingerprint]):
        ui.info(f"Pinned key {fingerprint} already in keyring.")
    else:
        ui.info(f"Importing the pinned key {fingerprint}...")
        runner.run(
            ["gpg", "--keyserver", KEYSERVER, "--recv-keys", fingerprint],
            error_msg=f"Importing the pinned key {fingerprint} failed.",
        )
    status = runner.output(
        ["gpg", "--status-fd", "1", "--verify", str(signature_path), str(image_path)],
        check=False,
    )
    if fingerprint.upper() not in _valid_signers(status):
        raise LimError(
            f"Signature verification failed: {image_path} carries no valid signature "
            f"of the pinned key {fingerprint}."
        )
    ui.info("Signature verification succeeded.")


def _missing_trust_anchor(plan: ImagePlan) -> str | None:
    if plan.signing_key_fingerprint is not None:
        return None
    if plan.image_checksum is None:
        return "the catalog pins neither a sha256/sha512 digest nor a signing key"
    weak_algorithm = WEAK_ALGORITHM_BY_DIGEST_LENGTH.get(len(plan.image_checksum))
    if weak_algorithm is not None:
        return f"the catalog pins only a {weak_algorithm} digest, which is too weak"
    return None


def confirm_unverified(plan: ImagePlan) -> None:
    reason = _missing_trust_anchor(plan)
    if reason is None:
        return
    ui.warning(f'Image "{plan.image_name}" cannot be verified: {reason}.')
    if not ui.confirm("Continue WITHOUT verification? "):
        raise LimError("Aborted: the image cannot be verified.")
    plan.verification_waived = True


def verify_image(plan: ImagePlan) -> None:
    ui.info("Verifying image...")
    if _missing_trust_anchor(plan) is not None:
        if not plan.verification_waived:
            raise LimError(
                f'Image "{plan.image_name}" has no trusted digest or signature. Aborting.'
            )
        ui.warning("Image verification was waived by the operator.")
        return
    if plan.image_checksum is not None:
        verify_checksum(plan.image_path, plan.image_checksum)
    if plan.signing_key_fingerprint is not None:
        verify_signature(
            plan.download_url, plan.image_path, plan.image_folder, plan.signing_key_fingerprint
        )
