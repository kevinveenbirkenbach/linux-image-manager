import hashlib
from pathlib import Path

from lim import catalog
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
KEYSERVER = "hkps://keyserver.ubuntu.com"
STATUS_PREFIX = "[GNUPG:] "
REJECTED_STATUS = ("BADSIG", "ERRSIG", "EXPSIG", "EXPKEYSIG", "REVKEYSIG")
VALIDSIG_TIMESTAMP_FIELD = 3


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
        raise LimError(
            f"Verification failed: {image_path} does not match its pinned {algorithm} "
            "checksum. Delete it and run lim again to download a fresh copy."
        )
    ui.info(f"{algorithm} checksum verified.")


def _status_lines(status: str) -> list[list[str]]:
    return [
        line.split()[1:]
        for line in status.splitlines()
        if line.startswith(STATUS_PREFIX) and len(line.split()) > 1
    ]


def _pinned_signature_times(lines: list[list[str]], fingerprint: str) -> list[int]:
    return [
        int(fields[VALIDSIG_TIMESTAMP_FIELD])
        for fields in lines
        if fields[0] == "VALIDSIG"
        and len(fields) > VALIDSIG_TIMESTAMP_FIELD
        and fields[VALIDSIG_TIMESTAMP_FIELD].isdigit()
        and fingerprint.upper() in {fields[1].upper(), fields[-1].upper()}
    ]


def signature_time(status: str, fingerprint: str) -> int | None:
    times = _pinned_signature_times(_status_lines(status), fingerprint)
    return max(times) if times else None


def detached_signature_problem(packets: str) -> str | None:
    kinds = [line.split(":")[1] for line in packets.splitlines() if line.startswith(":")]
    if not kinds:
        return "the signature file holds no OpenPGP packet"
    foreign = sorted({kind for kind in kinds if kind != "signature packet"})
    if foreign:
        return f"the signature file is no detached signature: it holds {', '.join(foreign)}"
    return None


def signature_problem(status: str, fingerprint: str, not_before: int) -> str | None:
    lines = _status_lines(status)
    rejected = sorted({fields[0] for fields in lines if fields[0] in REJECTED_STATUS})
    if rejected:
        return f"gpg reports {', '.join(rejected)}"
    if not any(fields[0] == "GOODSIG" for fields in lines):
        return "gpg reports no good signature"
    signed = signature_time(status, fingerprint)
    if signed is None:
        return f"it carries no valid signature of the pinned key {fingerprint}"
    if signed < not_before:
        return f"its signature predates the pinned floor {not_before} (older release?)"
    return None


def verify_signature(
    download_url: str,
    image_path: str | Path,
    image_folder: Path,
    fingerprint: str,
    not_before: int,
) -> None:
    signature_url = f"{download_url}.sig"
    signature_path = image_folder / (Path(str(image_path)).name + ".sig")
    ui.info(f"Downloading the image signature from {signature_url}...")
    runner.run(
        ["wget", "-q", "-O", str(signature_path), signature_url],
        error_msg=f"No signature could be downloaded from {signature_url}. Verification failed.",
    )
    packets = runner.output(
        ["gpg", "--list-packets", str(signature_path)],
        error_msg=f"gpg could not read the signature {signature_path}.",
    )
    problem = detached_signature_problem(packets)
    if problem is not None:
        raise LimError(f"Signature verification failed for {image_path}: {problem}.")
    keyserver = catalog.override("keyserver", KEYSERVER)
    ui.info(f"Fetching the pinned key {fingerprint} with its current revocation state...")
    runner.run(
        ["gpg", "--keyserver", keyserver, "--recv-keys", fingerprint],
        error_msg=f"Fetching the pinned key {fingerprint} from {keyserver} failed.",
    )
    status = runner.output(
        ["gpg", "--status-fd", "1", "--verify", str(signature_path), str(image_path)],
        error_msg=f"Signature verification failed: gpg rejected the signature of {image_path}. "
        "Delete it and run lim again to download a fresh copy.",
    )
    problem = signature_problem(status, fingerprint, not_before)
    if problem is not None:
        raise LimError(f"Signature verification failed for {image_path}: {problem}.")
    ui.info("Signature verification succeeded.")


def _missing_trust_anchor(plan: ImagePlan) -> str | None:
    if plan.signing_key_fingerprint is not None:
        return None
    if plan.image_checksum is None:
        return "lim knows neither a sha256 or sha512 checksum nor a signing key for it"
    weak_algorithm = WEAK_ALGORITHM_BY_DIGEST_LENGTH.get(len(plan.image_checksum))
    if weak_algorithm is not None:
        return f"lim knows only a {weak_algorithm} checksum for it, which is too weak"
    return None


def confirm_unverified(plan: ImagePlan) -> None:
    reason = _missing_trust_anchor(plan)
    if reason is None:
        return
    ui.warning(f'Image "{plan.image_name}" cannot be verified: {reason}.')
    if not ui.confirm("Continue WITHOUT verification?"):
        raise LimError("Aborted: the image cannot be verified.")
    plan.verification_waived = True


def verify_image(plan: ImagePlan) -> None:
    ui.info("Verifying image...")
    if _missing_trust_anchor(plan) is not None:
        if not plan.verification_waived:
            raise LimError(
                f'Image "{plan.image_name}" has no trusted digest or signature. Aborting.'
            )
        ui.warning("This image is used without verification, as you chose.")
        return
    if plan.image_checksum is not None:
        verify_checksum(plan.image_path, plan.image_checksum)
    if plan.signing_key_fingerprint is not None:
        if plan.signature_not_before is None:
            raise LimError(
                f'The catalog pins a signing key for "{plan.image_name}" but no '
                "signature_not_before; set it in lim/pins.yml."
            )
        verify_signature(
            plan.download_url,
            plan.image_path,
            plan.image_folder,
            plan.signing_key_fingerprint,
            plan.signature_not_before,
        )
