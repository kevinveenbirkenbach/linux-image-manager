from string import hexdigits

import pytest

from lim import catalog
from lim.core.errors import LimError
from lim.image.acquire import choosers, verify
from lim.image.plan import ImagePlan
from tests.unit.catalog.test_check_sources import check_sources


def test_every_distribution_of_the_menu_is_offered():
    offered = [name for name, _plan in check_sources.offered_images(())]
    assert len(offered) == len(set(offered))
    assert {name.split()[0] for name in offered} == set(choosers.DISTRIBUTION_CHOOSERS)
    for release in catalog.manjaro_gnome_releases():
        assert f"manjaro {release}" in offered


@pytest.mark.parametrize("broken", [{"image": "x.tar.gz"}, {"architecture": "vax"}])
def test_an_entry_that_lacks_a_field_is_named(answers, monkeypatch, broken):
    monkeypatch.setitem(catalog._SOURCE, "catalog", {"arch_rpi_images": {"4": broken}})
    answers("arch", "4")
    with pytest.raises(LimError, match="catalog"):
        choosers.choose_linux_image(ImagePlan())


@pytest.mark.parametrize(
    ("table", "name", "choose"),
    [
        ("raspios_images", "lite64", choosers.choose_raspios),
        ("retropie_images", "3", choosers.choose_retropie),
    ],
)
def test_a_catalog_older_than_the_memory_limit_still_works(
    answers, monkeypatch, table, name, choose
):
    entry = dict(catalog._load()[table][name])
    del entry["luks_memory_cost"]
    monkeypatch.setitem(catalog._load(), table, {name: entry})
    answers(name)
    plan = ImagePlan()
    choose(plan)
    assert plan.luks_memory_cost is None


def test_every_offered_image_is_asked_once_with_its_own_trust_anchor():
    sources = {name: item for item in check_sources.all_sources() for name in item.name.split(", ")}
    for name, plan in check_sources.offered_images(()):
        source = sources.pop(name)
        assert source.url == plan.download_url
        assert source.checksum == plan.image_checksum
        assert source.signed is (plan.signing_key_fingerprint is not None)
        assert source.smallest_bytes == check_sources.SMALLEST_IMAGE_BYTES
    assert list(sources) == ["retroflag script"]
    assert sources["retroflag script"].checksum == catalog.retroflag_script()["sha256"]
    urls = [source.url for source in check_sources.all_sources()]
    assert len(urls) == len(set(urls))


@pytest.mark.parametrize(("name", "plan"), check_sources.offered_images(()))
def test_every_offered_image_has_a_strong_checksum_or_a_pinned_key(name, plan):
    digest = plan.image_checksum or ""
    strong = len(digest) in verify.ALGORITHM_BY_DIGEST_LENGTH and set(digest) <= set(hexdigits)
    signed = plan.signing_key_fingerprint is not None and plan.signature_not_before is not None
    assert strong or signed, name


TABLES = {
    "arch_rpi_images": catalog.arch_rpi_images,
    "manjaro_gnome_releases": catalog.manjaro_gnome_releases,
    "mkinitcpio_modules_by_rpi": catalog.mkinitcpio_modules_by_rpi,
    "raspios_images": catalog.raspios_images,
    "retropie_images": catalog.retropie_images,
}


@pytest.mark.parametrize("name", TABLES)
def test_a_catalog_without_a_table_is_refused_when_it_is_needed(monkeypatch, name):
    monkeypatch.setitem(catalog._SOURCE, "catalog", {name: None})
    with pytest.raises(LimError, match=name):
        TABLES[name]()
