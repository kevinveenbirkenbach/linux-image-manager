import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from collections.abc import Callable
from functools import partial
from pathlib import Path

import yaml

from lim import catalog
from lim.image.acquire.choosers import ARCH_DOWNLOAD_URL
from lim.image.acquire.verify import (
    KEYSERVER,
    detached_signature_problem,
    signature_problem,
    signature_time,
)

API_URL = "https://api.github.com/"
CHUNK_SIZE = 1024 * 1024
TIMEOUT_SECONDS = 120
RELEASE_ASSETS = {
    "manjaro_arm_rpi4": r"^Manjaro-ARM-{key}-rpi4-[^-]+\.img\.xz$",
    "moode": r"-moode-r\d+-arm64-{key}\.zip$",
    "retropie": r"-{key}\.img\.gz$",
}
SOFT_FAILURES = (OSError, LookupError, subprocess.CalledProcessError)
ELF_MACHINES = {"armv7": 40, "aarch64": 183}
ARCHITECTURE_PROBE = "usr/bin/bash"
ELF_HEADER_BYTES = 20
PI_FIRMWARE = ("boot/start.elf", "boot/start4.elf")


class SignatureError(Exception):
    pass


def github(path: str, token: str) -> dict:
    request = urllib.request.Request(
        API_URL + path,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return json.load(response)


def download(url: str, target: Path) -> str:
    digest = hashlib.sha256()
    with (
        urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS) as response,
        target.open("wb") as handle,
    ):
        while chunk := response.read(CHUNK_SIZE):
            digest.update(chunk)
            handle.write(chunk)
    return digest.hexdigest()


def hash_url(url: str, workdir: Path) -> str:
    target = workdir / "download"
    try:
        return download(url, target)
    finally:
        target.unlink(missing_ok=True)


def asset_sha256(asset: dict, workdir: Path) -> str:
    digest = asset.get("digest") or ""
    if digest.startswith("sha256:"):
        return digest.removeprefix("sha256:")
    return hash_url(asset["browser_download_url"], workdir)


def find_asset(release: dict, pattern: str) -> dict:
    matches = [asset for asset in release["assets"] if re.search(pattern, asset["name"])]
    if len(matches) != 1:
        raise LookupError(
            f"{release['tag_name']}: {len(matches)} assets match {pattern}, expected one"
        )
    return matches[0]


def refresh_release(source: str, pin: dict, token: str, workdir: Path) -> dict:
    release = github(f"repos/{catalog.RELEASE_REPOSITORIES[source]}/releases/latest", token)
    if release["tag_name"] == pin["tag"] and all(
        image["sha256"] for image in pin["images"].values()
    ):
        return pin
    images = {}
    for key in pin["images"]:
        asset = find_asset(release, RELEASE_ASSETS[source].replace("{key}", re.escape(key)))
        images[key] = {"image": asset["name"], "sha256": asset_sha256(asset, workdir)}
    return {"tag": release["tag_name"], "images": images}


def refresh_retroflag(pin: dict, token: str, workdir: Path) -> dict:
    commit = github(f"repos/{catalog.RETROFLAG_REPOSITORY}/commits/HEAD", token)["sha"]
    sha256 = hash_url(catalog.RETROFLAG_URL.format(commit=commit), workdir)
    if sha256 == pin["sha256"]:
        return pin
    return {"commit": commit, "sha256": sha256}


def _gpg(arguments: list[str], gnupg: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["gpg", "--batch", "--homedir", str(gnupg), "--status-fd", "1", *arguments],
        capture_output=True,
        text=True,
        check=False,
        env={name: value for name, value in os.environ.items() if name != "GH_TOKEN"},
    )


def elf_machine(header: bytes) -> int | None:
    if len(header) < ELF_HEADER_BYTES or header[:4] != b"\x7fELF":
        return None
    return int.from_bytes(header[18:20], "little" if header[5] == 1 else "big")


def tarball_probe(image: Path) -> tuple[int | None, bool]:
    machine, probed, firmware = None, False, False
    with tarfile.open(image, "r|gz") as archive:
        for member in archive:
            name = member.name.removeprefix("./")
            if not member.isfile():
                continue
            if name in PI_FIRMWARE:
                firmware = True
            elif name == ARCHITECTURE_PROBE:
                probed = True
                machine = elf_machine(archive.extractfile(member).read(ELF_HEADER_BYTES))
            if probed and firmware:
                break
    return machine, firmware


def image_problem(image: Path, architecture: str) -> str | None:
    try:
        machine, firmware = tarball_probe(image)
    except (tarfile.TarError, EOFError) as error:
        return f"is no readable tarball ({error})"
    if machine is None:
        return f"holds no ELF {ARCHITECTURE_PROBE}"
    if machine != ELF_MACHINES[architecture]:
        return f"holds no {architecture} system (ELF machine {machine})"
    if not firmware:
        return f"holds no Raspberry Pi firmware ({' or '.join(PI_FIRMWARE)})"
    return None


def refresh_alarm(floors: dict, workdir: Path) -> dict:
    gnupg = workdir / "gnupg"
    gnupg.mkdir(mode=0o700)
    images = {entry["architecture"]: entry for entry in catalog.arch_rpi_images().values()}
    refreshed = dict(floors)
    for architecture, entry in images.items():
        fingerprint = entry["signing_key_fingerprint"]
        received = _gpg(["--keyserver", KEYSERVER, "--recv-keys", fingerprint], gnupg)
        received.check_returncode()
        image = workdir / entry["image"]
        signature = workdir / (entry["image"] + ".sig")
        download(ARCH_DOWNLOAD_URL + entry["image"], image)
        download(ARCH_DOWNLOAD_URL + entry["image"] + ".sig", signature)
        packets = _gpg(["--list-packets", str(signature)], gnupg)
        packets.check_returncode()
        status = _gpg(["--verify", str(signature), str(image)], gnupg).stdout
        problem = (
            detached_signature_problem(packets.stdout)
            or signature_problem(status, fingerprint, floors[architecture])
            or image_problem(image, architecture)
        )
        image.unlink()
        if problem is not None:
            raise SignatureError(f"{entry['image']}: {problem}")
        refreshed[architecture] = signature_time(status, fingerprint)
    return refreshed


def refresh(current: dict, token: str, workdir: Path) -> dict:
    jobs = {
        "alarm_signature_not_before": partial(
            refresh_alarm, current["alarm_signature_not_before"], workdir
        ),
        "retroflag": partial(refresh_retroflag, current["retroflag"], token, workdir),
    }
    for source in RELEASE_ASSETS:
        jobs[source] = partial(refresh_release, source, current[source], token, workdir)
    return {**current, **{key: _attempt(key, job, current[key]) for key, job in jobs.items()}}


def _attempt(key: str, job: Callable[[], dict], pin: dict) -> dict:
    try:
        return job()
    except SOFT_FAILURES as error:
        print(f"::warning::{key} kept its pin: {error}")
        return pin


def main() -> int:
    token = os.environ["GH_TOKEN"]
    with tempfile.TemporaryDirectory() as workdir:
        refreshed = refresh(catalog.pins(), token, Path(workdir))
    catalog.PINS_PATH.write_text(yaml.safe_dump(refreshed, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
