import pytest
import yaml

from lim import catalog
from lim.core.errors import LimError
from lim.image.acquire import choosers, verify
from lim.image.plan import ImagePlan

MIRROR = "http://127.0.0.1:8080/"
KEYSERVER = "hkp://127.0.0.1:8081"


@pytest.fixture
def alternative_catalog(tmp_path, monkeypatch):
    monkeypatch.setitem(catalog._SOURCE, "catalog", catalog._SOURCE["catalog"])
    entries = catalog._load()
    entries = {**entries, "arch_download_url": MIRROR, "keyserver": KEYSERVER}
    entries["arch_rpi_images"] = {
        "4": {**entries["arch_rpi_images"]["4"], "image": "mirrored.tar.gz"}
    }
    path = tmp_path / "catalog.yml"
    path.write_text(yaml.safe_dump(entries))
    catalog.use_catalog(path)
    return path


@pytest.mark.usefixtures("alternative_catalog")
def test_alternative_catalog_replaces_entries_and_sources(answers):
    plan = ImagePlan()
    answers("4")
    choosers.choose_arch(plan)
    assert list(catalog.arch_rpi_images()) == ["4"]
    assert plan.download_url == f"{MIRROR}mirrored.tar.gz"


@pytest.mark.usefixtures("alternative_catalog")
def test_alternative_keyserver_serves_the_pinned_key(tmp_path, fake_runner):
    image = tmp_path / "image.img"
    image.write_bytes(b"content")
    fingerprint = catalog.arch_rpi_images()["4"]["signing_key_fingerprint"]
    fake_runner.outputs["--list-packets"] = ":signature packet: algo 22\n"
    fake_runner.outputs["--status-fd"] = (
        f"[GNUPG:] GOODSIG {fingerprint[-16:]} builder\n"
        f"[GNUPG:] VALIDSIG {fingerprint} 2026-12-06 1796000000 0 4 0 22 10 00 {fingerprint}"
    )
    verify.verify_signature(f"{MIRROR}image.img", image, tmp_path, fingerprint, 0)
    assert fake_runner.find("--recv-keys") == [
        ["gpg", "--keyserver", KEYSERVER, "--recv-keys", fingerprint]
    ]


def test_bundled_catalog_keeps_the_built_in_sources(answers):
    plan = ImagePlan()
    answers("4")
    choosers.choose_arch(plan)
    assert plan.base_download_url == choosers.ARCH_DOWNLOAD_URL
    assert catalog.override("keyserver", verify.KEYSERVER) == verify.KEYSERVER


def test_missing_alternative_catalog_is_refused(tmp_path, monkeypatch):
    monkeypatch.setitem(catalog._SOURCE, "catalog", catalog._SOURCE["catalog"])
    with pytest.raises(LimError, match="does not exist"):
        catalog.use_catalog(tmp_path / "missing.yml")
    assert catalog._SOURCE["catalog"] == catalog.CATALOG_PATH


def test_catalog_contains_all_sections():
    assert catalog.arch_rpi_images()
    assert catalog.manjaro_gnome_releases()
    assert catalog.retropie_images()
    assert catalog.mkinitcpio_modules_by_rpi()


def test_arch_entries_are_complete():
    for version, entry in catalog.arch_rpi_images().items():
        assert entry["image"], version
        assert entry["luks_memory_cost"].isdigit(), version
        assert isinstance(entry["signature_not_before"], int), version


def test_pinned_release_images_resolve_to_a_download():
    images = [
        catalog.release_image("moode", "lite"),
        catalog.manjaro_gnome_releases()["raspberrypi"],
        *catalog.retropie_images().values(),
    ]
    for entry in images:
        assert entry["url"].startswith("https://github.com/"), entry
        assert entry["url"].endswith("/"), entry
        assert entry["image"], entry
        assert entry["checksum"] is None or len(entry["checksum"]) == 64, entry


def test_retroflag_pin_is_a_commit_and_sha256():
    script = catalog.retroflag_script()
    assert script["url"].startswith("https://raw.githubusercontent.com/")
    assert len(script["sha256"]) == 64


def test_mkinitcpio_covers_every_arch_rpi_version():
    assert set(catalog.mkinitcpio_modules_by_rpi()) == set(catalog.arch_rpi_images())


def test_manjaro_entries_have_url_and_image():
    for release, entry in catalog.manjaro_gnome_releases().items():
        assert entry["url"].startswith("https://"), release
        assert entry["image"], release


class TestCatalogAndChooser:
    def test_catalog_exposes_raspios_latest_endpoints(self):
        images = catalog.raspios_images()
        assert images["lite64"]["source_url"].endswith("raspios_lite_arm64_latest")
        assert images["lite64"]["image"].endswith(".img.xz")

    def test_choose_raspios_sets_source_and_defaults(self, answers):
        answers("lite64")
        plan = ImagePlan(distribution="raspios")
        choosers.choose_raspios(plan)
        assert plan.source_url.endswith("raspios_lite_arm64_latest")
        assert plan.image_name.endswith(".img.xz")
        assert plan.root_filesystem == "ext4"
        assert plan.boot_size == "+512M"

    def test_unknown_variant_raises(self, answers):
        answers("lite999")
        with pytest.raises(LimError, match="isn't supported"):
            choosers.choose_raspios(ImagePlan(distribution="raspios"))

    def test_moode_refuses_32_bit_targets(self, answers):
        answers("n")
        plan = ImagePlan(distribution="moode")
        with pytest.raises(LimError, match="64-bit"):
            choosers.choose_moode(plan)
        assert plan.image_name is None

    def test_moode_marks_its_image_aarch64(self, answers):
        answers("y")
        plan = ImagePlan(distribution="moode")
        choosers.choose_moode(plan)
        assert plan.architecture == "aarch64"
        assert plan.image_name == catalog.release_image("moode", "lite")["image"]

    def test_raspios_is_registered(self):
        assert choosers.DISTRIBUTION_CHOOSERS["raspios"] is choosers.choose_raspios


class TestSourceUrlOverride:
    def test_source_url_wins_over_derived(self):
        plan = ImagePlan(
            base_download_url="http://x/", image_name="a.img.xz", source_url="http://latest"
        )
        assert plan.download_url == "http://latest"

    def test_falls_back_to_base_plus_name(self):
        plan = ImagePlan(base_download_url="http://x/", image_name="a.img.xz")
        assert plan.download_url == "http://x/a.img.xz"
