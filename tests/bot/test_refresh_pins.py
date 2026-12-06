import importlib.util
import io
import tarfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / ".github" / "scripts" / "refresh_pins.py"
SPEC = importlib.util.spec_from_file_location("refresh_pins", SCRIPT)
refresh_pins = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(refresh_pins)

DIGEST = "a" * 64
FINGERPRINT = "68B3537F39A313B3E574D06777193F152BDBE6A6"
DETACHED = (
    "# off=0 ctb=89 tag=2 hlen=3 plen=307\n:signature packet: algo 1, keyid 77193F152BDBE6A6\n"
)


def add_file(archive, name, content):
    member = tarfile.TarInfo("./" + name)
    member.size = len(content)
    archive.addfile(member, io.BytesIO(content))


def system_tarball(target, architecture, *, firmware):
    machine = refresh_pins.ELF_MACHINES[architecture].to_bytes(2, "little")
    header = b"\x7fELF\x01\x01\x01" + bytes(11) + machine
    with tarfile.open(target, "w:gz") as archive:
        if firmware:
            add_file(archive, refresh_pins.PI_FIRMWARE[0], b"firmware")
        add_file(archive, refresh_pins.ARCHITECTURE_PROBE, header)


def release(tag, *names):
    return {
        "tag_name": tag,
        "assets": [
            {"name": name, "digest": f"sha256:{DIGEST}", "browser_download_url": name}
            for name in names
        ],
    }


def pin(tag, sha256):
    return {"tag": tag, "images": {"rpi4_400": {"image": "old.img.gz", "sha256": sha256}}}


@pytest.fixture
def latest(monkeypatch):
    def serve(answer):
        monkeypatch.setattr(refresh_pins, "github", lambda path, token: answer)

    return serve


class TestRefreshRelease:
    def test_current_complete_pin_is_kept(self, latest, tmp_path):
        latest(release("4.8"))
        current = pin("4.8", DIGEST)
        assert refresh_pins.refresh_release("retropie", current, "token", tmp_path) is current

    def test_new_release_pins_the_matching_asset_by_its_digest(self, latest, tmp_path):
        latest(release("4.9", "retropie-bookworm-4.9-rpi4_400.img.gz", "notes.txt"))
        refreshed = refresh_pins.refresh_release("retropie", pin("4.8", None), "token", tmp_path)
        assert refreshed == {
            "tag": "4.9",
            "images": {
                "rpi4_400": {"image": "retropie-bookworm-4.9-rpi4_400.img.gz", "sha256": DIGEST}
            },
        }

    def test_release_without_the_asset_is_refused(self, latest, tmp_path):
        latest(release("4.9", "retropie-bookworm-4.9-rpi5.img.gz"))
        with pytest.raises(LookupError):
            refresh_pins.refresh_release("retropie", pin("4.8", DIGEST), "token", tmp_path)


class TestRefreshRetroflag:
    def test_moved_branch_with_the_same_script_keeps_the_pin(self, latest, monkeypatch, tmp_path):
        latest({"sha": "new"})
        monkeypatch.setattr(refresh_pins, "hash_url", lambda url, workdir: DIGEST)
        current = {"commit": "old", "sha256": DIGEST}
        assert refresh_pins.refresh_retroflag(current, "token", tmp_path) is current

    def test_changed_script_moves_the_pin(self, latest, monkeypatch, tmp_path):
        latest({"sha": "new"})
        monkeypatch.setattr(refresh_pins, "hash_url", lambda url, workdir: "b" * 64)
        refreshed = refresh_pins.refresh_retroflag(
            {"commit": "old", "sha256": DIGEST}, "token", tmp_path
        )
        assert refreshed == {"commit": "new", "sha256": "b" * 64}


class TestRefreshAlarm:
    @pytest.fixture
    def signed_at(self, monkeypatch):
        def sign(timestamp, packets, swapped=(), generic=()):
            status = (
                f"[GNUPG:] GOODSIG 77193F152BDBE6A6 Arch Linux ARM\n"
                f"[GNUPG:] VALIDSIG {FINGERPRINT} 2026-01-01 {timestamp} 0 4 0 1 8 00 "
                f"{FINGERPRINT}\n"
            )
            monkeypatch.setattr(
                refresh_pins,
                "_gpg",
                lambda arguments, gnupg: refresh_pins.subprocess.CompletedProcess(
                    arguments, 0, packets if "--list-packets" in arguments else status, ""
                ),
            )

            def download(url, target):
                if url.endswith(".sig"):
                    target.write_bytes(b"x")
                    return
                requested = next(arch for arch in refresh_pins.ELF_MACHINES if arch in url)
                other = next(arch for arch in refresh_pins.ELF_MACHINES if arch != requested)
                system_tarball(
                    target,
                    other if requested in swapped else requested,
                    firmware=requested not in generic,
                )

            monkeypatch.setattr(refresh_pins, "download", download)

        return sign

    def test_newer_signature_raises_every_floor(self, signed_at, tmp_path):
        signed_at(300, DETACHED)
        floors = {"armv7": 100, "aarch64": 200}
        assert refresh_pins.refresh_alarm(floors, tmp_path) == {"armv7": 300, "aarch64": 300}

    def test_other_architecture_tarball_never_raises_the_floor(self, signed_at, tmp_path):
        signed_at(300, DETACHED, swapped=("aarch64",))
        with pytest.raises(refresh_pins.SignatureError, match="holds no aarch64 system"):
            refresh_pins.refresh_alarm({"armv7": 100, "aarch64": 200}, tmp_path)

    def test_other_product_of_the_same_architecture_never_raises_the_floor(
        self, signed_at, tmp_path
    ):
        signed_at(300, DETACHED, generic=("aarch64",))
        with pytest.raises(refresh_pins.SignatureError, match="holds no Raspberry Pi firmware"):
            refresh_pins.refresh_alarm({"armv7": 100, "aarch64": 200}, tmp_path)

    def test_unreadable_tarball_is_refused_without_a_traceback(self, tmp_path):
        image = tmp_path / "image.tar.gz"
        image.write_bytes(b"truncated")
        assert "no readable tarball" in refresh_pins.image_problem(image, "aarch64")

    def test_truncated_probe_binary_is_refused(self, tmp_path):
        image = tmp_path / "image.tar.gz"
        probe = tarfile.TarInfo(refresh_pins.ARCHITECTURE_PROBE)
        probe.size = 5
        with tarfile.open(image, "w:gz") as archive:
            archive.addfile(probe, io.BytesIO(b"\x7fELF\x01"))
        assert "holds no ELF" in refresh_pins.image_problem(image, "aarch64")

    def test_tarball_without_the_probe_binary_is_refused(self, tmp_path):
        image = tmp_path / "image.tar.gz"
        with tarfile.open(image, "w:gz"):
            pass
        assert "holds no ELF" in refresh_pins.image_problem(image, "aarch64")

    def test_signature_older_than_the_floor_stops_the_bot(self, signed_at, tmp_path):
        signed_at(50, DETACHED)
        with pytest.raises(refresh_pins.SignatureError, match="predates"):
            refresh_pins.refresh_alarm({"armv7": 100, "aarch64": 100}, tmp_path)

    def test_signature_carrying_its_own_data_stops_the_bot(self, signed_at, tmp_path):
        signed_at(300, f"{DETACHED}:literal data packet:\n\tmode b, created 0\n")
        with pytest.raises(refresh_pins.SignatureError, match="no detached signature"):
            refresh_pins.refresh_alarm({"armv7": 100, "aarch64": 100}, tmp_path)


class TestGpg:
    def test_gpg_never_inherits_the_github_token(self, monkeypatch, tmp_path):
        seen = {}

        def run(command, **options):
            seen.update(options["env"])
            return refresh_pins.subprocess.CompletedProcess(command, 0, "", "")

        monkeypatch.setenv("GH_TOKEN", "secret")
        monkeypatch.setenv("LANG", "C")
        monkeypatch.setattr(refresh_pins.subprocess, "run", run)
        refresh_pins._gpg(["--version"], tmp_path)
        assert "GH_TOKEN" not in seen
        assert seen["LANG"] == "C"


class TestRefresh:
    def test_unreachable_source_keeps_its_pin_and_the_rest_refreshes(self, monkeypatch, tmp_path):
        def unreachable(*arguments):
            raise OSError("offline")

        monkeypatch.setattr(refresh_pins, "refresh_alarm", unreachable)
        monkeypatch.setattr(refresh_pins, "refresh_retroflag", lambda *arguments: "fresh")
        monkeypatch.setattr(refresh_pins, "refresh_release", lambda *arguments: "fresh")
        current = dict.fromkeys(
            ("alarm_signature_not_before", "retroflag", *refresh_pins.RELEASE_ASSETS), "stale"
        )
        refreshed = refresh_pins.refresh(current, "token", tmp_path)
        assert refreshed.pop("alarm_signature_not_before") == "stale"
        assert set(refreshed.values()) == {"fresh"}
