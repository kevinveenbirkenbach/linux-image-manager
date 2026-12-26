import hashlib

import pytest
import yaml

from lim import catalog
from lim.core.errors import LimError
from lim.image import crossarch
from lim.image.acquire import choosers, verify
from lim.image.plan import ImagePlan

MIRROR = "http://127.0.0.1:8080/"
KEYSERVER = "hkp://127.0.0.1:8081"
SMALLEST_BOARD_KIB = 512 * 1024
RASPBERRY_PI_PICKS = [
    *[(choosers.choose_raspios, (variant,)) for variant in catalog.raspios_images()],
    *[(choosers.choose_retropie, (version,)) for version in catalog.retropie_images()],
    (choosers.choose_manjaro, ("raspberrypi",)),
]
PICKS_FOR_SMALL_BOARDS = [
    *[pick for pick in RASPBERRY_PI_PICKS if pick[1][0] not in ("4", "raspberrypi")],
    (choosers.choose_moode, ("y",)),
]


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
    catalog.use_catalog(path, _sha256(path))
    return path


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_alternative_catalog_with_another_digest_is_refused(tmp_path, monkeypatch):
    monkeypatch.setitem(catalog._SOURCE, "catalog", catalog._SOURCE["catalog"])
    bundled = catalog._load()
    path = tmp_path / "catalog.yml"
    path.write_text(yaml.safe_dump({**bundled, "keyserver": KEYSERVER}))
    with pytest.raises(LimError, match="not the pinned"):
        catalog.use_catalog(path, "0" * 64)
    assert catalog._load() is bundled


def test_uppercase_pin_selects_the_alternative_catalog(tmp_path, monkeypatch):
    monkeypatch.setitem(catalog._SOURCE, "catalog", catalog._SOURCE["catalog"])
    path = tmp_path / "catalog.yml"
    path.write_text(yaml.safe_dump({"arch_rpi_images": {}}))
    catalog.use_catalog(path, _sha256(path).upper())
    assert catalog.arch_rpi_images() == {}


def test_catalog_swapped_after_the_digest_check_stays_unused(alternative_catalog):
    alternative_catalog.write_text(yaml.safe_dump({"arch_rpi_images": {}}))
    assert list(catalog.arch_rpi_images()) == ["4"]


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
    bundled = catalog._load()
    with pytest.raises(LimError, match="does not exist"):
        catalog.use_catalog(tmp_path / "missing.yml", "0" * 64)
    assert catalog._load() is bundled


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"", "not a YAML mapping"),
        (b"- arch_rpi_images\n- raspios_images\n", "not a YAML mapping"),
        (b"just a scalar\n", "not a YAML mapping"),
        (b"arch_rpi_images: [unclosed\n", "cannot be parsed as YAML"),
    ],
)
def test_pinned_catalog_that_is_no_mapping_is_refused(tmp_path, monkeypatch, content, reason):
    monkeypatch.setitem(catalog._SOURCE, "catalog", catalog._SOURCE["catalog"])
    bundled = catalog._load()
    path = tmp_path / "catalog.yml"
    path.write_bytes(content)
    with pytest.raises(LimError, match=reason):
        catalog.use_catalog(path, _sha256(path))
    assert catalog._load() is bundled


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
    def test_choose_raspios_takes_the_picked_catalog_entry(self, answers):
        answers("lite64")
        plan = ImagePlan(distribution="raspios")
        choosers.choose_raspios(plan)
        entry = catalog.raspios_images()["lite64"]
        assert plan.source_url == entry["source_url"]
        assert plan.image_name == entry["image"]

    @pytest.mark.parametrize(("chooser", "picks"), RASPBERRY_PI_PICKS)
    def test_every_raspberry_pi_pick_names_one_qemu_handler(self, answers, chooser, picks):
        answers(*picks)
        plan = ImagePlan()
        chooser(plan)
        assert plan.architecture in crossarch._HANDLERS

    @pytest.mark.parametrize(
        ("chooser", "picks"),
        [(choosers.choose_retropie, ("1",)), (choosers.choose_raspios, ("lite32",))],
    )
    def test_armv6_host_builds_the_armv6_images_natively(
        self, answers, monkeypatch, chooser, picks
    ):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "armv6l")
        answers(*picks)
        plan = ImagePlan()
        chooser(plan)
        assert crossarch.runs_natively(plan.architecture)

    @pytest.mark.parametrize("variant", list(catalog.raspios_images()))
    def test_raspios_pick_needs_no_verification_waiver(self, answers, variant):
        answers(variant)
        plan = ImagePlan(distribution="raspios")
        choosers.choose_raspios(plan)
        verify.confirm_unverified(plan)
        assert plan.verification_waived is False

    @pytest.mark.parametrize(("chooser", "picks"), PICKS_FOR_SMALL_BOARDS)
    def test_a_disk_opens_with_a_quarter_of_512_mb(self, answers, chooser, picks):
        answers(*picks)
        plan = ImagePlan()
        chooser(plan)
        assert int(plan.luks_memory_cost) <= SMALLEST_BOARD_KIB // 4

    def test_raspios_download_with_another_digest_is_refused(self, answers, tmp_path):
        answers("lite64")
        plan = ImagePlan(distribution="raspios", image_folder=tmp_path)
        choosers.choose_raspios(plan)
        plan.image_path.write_bytes(b"not the published image")
        with pytest.raises(LimError, match="does not match its pinned sha256"):
            verify.verify_image(plan)

    def test_unknown_variant_raises(self):
        with pytest.raises(LimError, match="isn't supported"):
            choosers.apply_raspios(ImagePlan(distribution="raspios"), "lite999")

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


class TestSourceUrlOverride:
    def test_source_url_wins_over_derived(self):
        plan = ImagePlan(
            base_download_url="http://x/", image_name="a.img.xz", source_url="http://latest"
        )
        assert plan.download_url == "http://latest"

    def test_falls_back_to_base_plus_name(self):
        plan = ImagePlan(base_download_url="http://x/", image_name="a.img.xz")
        assert plan.download_url == "http://x/a.img.xz"
