import pytest

from lim.core import profiles
from lim.core.errors import LimError
from lim.image.acquire import choosers


def _guided_profile(**changes: object) -> dict:
    data = {
        "architecture": "aarch64",
        "partition_layout": "boot and LUKS root",
        "command": "guided",
        "distribution": "raspios",
        "catalog": {"table": "raspios_images", "key": "lite64"},
        "answers": {"login_user": "pi"},
    }
    return {**data, **changes}


def test_every_shipped_profile_resolves_against_the_catalog():
    loaded = [profiles.load(name) for name in profiles.names()]
    assert loaded
    for profile in loaded:
        assert (profile.source is None) == (profile.command not in profiles.IMAGE_COMMANDS)


@pytest.mark.parametrize("field", profiles.REQUIRED_FIELDS)
def test_a_missing_required_field_is_refused(field):
    data = _guided_profile()
    del data[field]
    with pytest.raises(LimError, match="missing fields"):
        profiles.parse("broken", data)


@pytest.mark.parametrize("field", profiles.IMAGE_FIELDS)
def test_an_image_command_needs_the_image_fields(field):
    data = _guided_profile(command="image")
    del data[field]
    with pytest.raises(LimError, match="writes an image"):
        profiles.parse("broken", data)


def test_raid1_needs_no_image_fields():
    data = _guided_profile(command="raid1")
    del data["distribution"], data["catalog"]
    assert profiles.parse("server", data).source is None


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"catalog": {"table": "raspios_images", "key": "lite999"}}, "has no key"),
        ({"catalog": {"table": "unknown_images", "key": "1"}}, "unknown catalog table"),
        ({"distribution": "arch"}, "belongs to raspios"),
        ({"command": "format-everything"}, "unknown lim command"),
        ({"answers": {}}, "non-empty mapping"),
        ({"extra": "x"}, "unknown fields"),
    ],
)
def test_an_invalid_profile_is_refused(changes, message):
    with pytest.raises(LimError, match=message):
        profiles.parse("broken", _guided_profile(**changes))


def test_every_profile_catalog_table_has_a_guided_applier():
    assert set(choosers.CATALOG_APPLIERS) == set(profiles.CATALOG_TABLES)


@pytest.mark.parametrize("name", ["missing", "../distributions"])
def test_an_unknown_profile_name_is_refused(name):
    with pytest.raises(LimError, match="Unknown profile"):
        profiles.load(name)
