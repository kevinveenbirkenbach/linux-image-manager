import json

import pytest

from lim.core.errors import LimError
from lim.image.security.tang import clevis
from tests.unit.image.tang.conftest import ADV, FakeLuks, b64

RELAY = "http://192.168.7.9:7500"
DIRECT = "http://10.8.0.1:7500"
URLS = frozenset({RELAY, DIRECT})
OTHER_ADV = {"keys": [{"kty": "EC", "alg": "ES512", "x": "rotated"}]}
DEVICE = "/dev/sda2"


def _bindings(*slots):
    fake = FakeLuks()
    for slot, adv in slots:
        fake.add(slot, (RELAY, DIRECT), adv)
    return clevis.bindings(fake.metadata())


class TestArgv:
    def test_bind_is_one_sss_pin_with_threshold_1_over_relay_and_direct(self):
        config = clevis.pin_config(ADV, RELAY, DIRECT)
        argv = clevis.bind_argv(DEVICE, config)
        assert argv == ["clevis", "luks", "bind", "-d", DEVICE, "-y", "sss", config]
        assert json.loads(config) == {
            "t": 1,
            "pins": {"tang": [{"url": RELAY, "adv": ADV}, {"url": DIRECT, "adv": ADV}]},
        }

    def test_unbind_names_one_slot_without_a_prompt(self):
        argv = clevis.unbind_argv(DEVICE, 3)
        assert argv == ["clevis", "luks", "unbind", "-d", DEVICE, "-s", "3", "-f"]


class TestParsing:
    def test_list_output_yields_pin_threshold_and_urls(self):
        sss = {"t": 1, "pins": {"tang": [{"url": RELAY}, {"url": DIRECT}]}}
        text = (
            f"1: sss '{json.dumps(sss)}'\n2: tang '{json.dumps({'url': DIRECT})}'\ngarbage line\n"
        )
        listed = clevis.parse_list(text)
        assert listed == {
            1: clevis.ListedPin("sss", 1, URLS),
            2: clevis.ListedPin("tang", None, frozenset({DIRECT})),
        }
        assert clevis.listed_matches(listed, 1, URLS)
        assert not clevis.listed_matches(listed, 2, URLS)

    def test_an_unreadable_list_line_is_refused(self):
        with pytest.raises(LimError, match="clevis luks list"):
            clevis.parse_list("1: tang '{\"t\": 1}'")

    def test_metadata_yields_slot_urls_and_advertisement(self):
        (binding,) = _bindings((1, ADV))
        assert (binding.slot, binding.urls) == (1, URLS)
        assert clevis.carries(binding, clevis.canonical_keys(ADV), URLS)

    def test_a_jws_advertisement_matches_its_key_set(self):
        jws = {"payload": b64(ADV), "protected": "x", "signature": "y"}
        assert clevis.canonical_keys(jws) == clevis.canonical_keys(ADV)

    def test_empty_metadata_has_no_binding(self):
        assert clevis.bindings("") == []

    @pytest.mark.parametrize("text", ["[1]", '{"payload": "@@"}', '{"x": 1}', "no json"])
    def test_advertisement_without_keys_is_refused(self, tmp_path, text):
        path = tmp_path / "adv.jws"
        path.write_text(text)
        with pytest.raises(LimError, match=r"--tang-adv|key set"):
            clevis.read_adv(path)


class TestDuplicates:
    def test_the_slot_carrying_the_given_advertisement_is_kept(self):
        found = _bindings((1, OTHER_ADV), (2, ADV))
        keep, extra = clevis.resolve_duplicates(found, clevis.canonical_keys(ADV), URLS)
        assert (keep.slot, [binding.slot for binding in extra]) == (2, [1])

    def test_both_carrying_keeps_the_lower_slot(self):
        found = _bindings((4, ADV), (2, ADV))
        keep, extra = clevis.resolve_duplicates(found, clevis.canonical_keys(ADV), URLS)
        assert (keep.slot, [binding.slot for binding in extra]) == (2, [4])

    def test_neither_carrying_is_refused_naming_both(self):
        found = _bindings((1, OTHER_ADV), (2, OTHER_ADV))
        with pytest.raises(LimError, match="keyslots 1, 2"):
            clevis.resolve_duplicates(found, clevis.canonical_keys(ADV), URLS)

    def test_groups_join_slots_sharing_a_tang_url(self):
        fake = FakeLuks()
        fake.add(1, (RELAY, DIRECT), ADV)
        fake.add(2, (DIRECT,), OTHER_ADV)
        fake.add(3, ("http://elsewhere",), ADV)
        groups = clevis.duplicate_groups(clevis.bindings(fake.metadata()))
        assert [[binding.slot for binding in group] for group in groups] == [[1, 2]]
