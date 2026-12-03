from lim import catalog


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
