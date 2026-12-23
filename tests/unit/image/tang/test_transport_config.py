import pytest

from lim.core.errors import LimError
from lim.image.security.tang import validate
from lim.image.security.tang.options import TangOptions


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o644, 0o660])
def test_config_readable_by_group_or_others_is_refused_naming_file_and_mode(
    write_config, adv_file, wireguard_config, mode
):
    path = write_config(wireguard_config, mode)
    options = TangOptions(
        "http://10.8.0.1:7500",
        "wireguard",
        path,
        adv_file,
        "http://192.168.7.9:7500",
        remove=False,
    )
    with pytest.raises(LimError) as caught:
        validate.validate(options, "boot-update")
    assert str(path) in str(caught.value)
    assert f"{mode:04o}" in str(caught.value)


def test_config_with_unknown_version_is_refused(bind, wireguard_config):
    wireguard_config["version"] = 2
    with pytest.raises(LimError, match="version"):
        validate.validate(bind(wireguard_config), "boot-update")


@pytest.mark.parametrize("where", ["top", "wireguard"])
def test_config_with_unknown_key_is_refused(bind, wireguard_config, where):
    target = wireguard_config if where == "top" else wireguard_config["wireguard"]
    target["surprise"] = 1
    with pytest.raises(LimError, match="surprise"):
        validate.validate(bind(wireguard_config), "boot-update")


def test_config_that_repeats_a_key_is_refused(bind, wireguard_config):
    options = bind(wireguard_config)
    text = options.transport_config.read_text()
    options.transport_config.write_text(text.replace("{", '{"relay_address": "*", ', 1))
    with pytest.raises(LimError, match="names each key once"):
        validate.validate(options, "boot-update")


def test_config_missing_a_key_is_refused(bind, wireguard_config):
    del wireguard_config["retry_seconds"]
    with pytest.raises(LimError, match="retry_seconds"):
        validate.validate(bind(wireguard_config), "boot-update")


def test_config_with_the_other_transports_section_is_refused(bind, wireguard_config, tor_config):
    wireguard_config["tor"] = tor_config["tor"]
    with pytest.raises(LimError, match="tor"):
        validate.validate(bind(wireguard_config), "boot-update")


def test_transport_flag_must_match_the_config(bind, wireguard_config):
    with pytest.raises(LimError, match="does not match"):
        validate.validate(bind(wireguard_config, transport="tor"), "boot-update")


def test_relay_address_must_be_a_literal_ip(bind, wireguard_config):
    wireguard_config["relay_address"] = "relay.example.org"
    with pytest.raises(LimError, match="relay_address"):
        validate.validate(bind(wireguard_config), "boot-update")


@pytest.mark.parametrize(
    ("window", "grace", "retry"),
    [(10, 5, 300), (10, 5, 301), (1, 5, 60), (5, 1, 60), (5, 1, 61)],
)
def test_retry_not_shorter_than_window_and_grace_is_refused_naming_all_three(
    bind, wireguard_config, window, grace, retry
):
    wireguard_config.update(window_minutes=window, grace_minutes=grace, retry_seconds=retry)
    with pytest.raises(LimError) as caught:
        validate.validate(bind(wireguard_config), "boot-update")
    message = str(caught.value)
    assert "retry_seconds" in message
    assert "window_minutes" in message
    assert "grace_minutes" in message


def test_retry_just_below_both_limits_passes(bind, wireguard_config):
    wireguard_config.update(window_minutes=10, grace_minutes=5, retry_seconds=299)
    validate.validate(bind(wireguard_config), "boot-update")
