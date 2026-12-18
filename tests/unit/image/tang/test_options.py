import pytest

from lim import cli
from lim.core.errors import LimError
from lim.image.security.tang import validate
from lim.image.security.tang.options import TangOptions

ONION = "abcdefghijklmnop.onion"


@pytest.fixture
def bind(write_config, adv_file):
    def build(data, **overrides):
        values = {
            "url": "http://10.8.0.1:7500",
            "transport": data["transport"],
            "transport_config": write_config(data, 0o600),
            "adv": adv_file,
            "relay_url": "http://192.168.7.9:7500",
            "remove": False,
        }
        values.update(overrides)
        return TangOptions(**values)

    return build


def test_valid_wireguard_binding_passes(bind, wireguard_config):
    validate.validate(bind(wireguard_config), "boot-update")
    validate.validate(bind(wireguard_config), "image")


def test_valid_tor_binding_passes(bind, tor_config):
    options = bind(tor_config, url=f"http://{ONION}:80")
    validate.validate(options, "image")


def test_no_flags_validate_for_every_type():
    nothing = TangOptions(None, None, None, None, None, remove=False)
    validate.validate(nothing, "single")
    validate.validate(nothing, "boot-update")


@pytest.mark.parametrize(
    ("missing", "flag"),
    [
        ("url", "--tang-url"),
        ("transport", "--tang-transport"),
        ("transport_config", "--tang-transport-config"),
        ("adv", "--tang-adv"),
        ("relay_url", "--tang-relay-url"),
    ],
)
def test_each_missing_companion_flag_is_named(bind, wireguard_config, missing, flag):
    options = bind(wireguard_config, **{missing: None})
    with pytest.raises(LimError, match=flag):
        validate.validate(options, "boot-update")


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


def test_wireguard_url_outside_allowed_ips_is_refused(bind, wireguard_config):
    options = bind(wireguard_config, url="http://10.9.0.1:7500")
    with pytest.raises(LimError, match="AllowedIPs"):
        validate.validate(options, "boot-update")


def test_wireguard_url_inside_a_wider_allowed_network_passes(bind, wireguard_config):
    options = bind(wireguard_config, url="http://192.168.7.200:7500")
    validate.validate(options, "boot-update")


def test_wireguard_hostname_url_is_refused(bind, wireguard_config):
    options = bind(wireguard_config, url="http://tang.example.org:7500")
    with pytest.raises(LimError, match="--tang-url"):
        validate.validate(options, "boot-update")


def test_wireguard_allowed_ips_of_the_interface_section_do_not_count(bind, wireguard_config):
    wireguard_config["wireguard"]["config"] = (
        "[Interface]\nAllowedIPs = 10.9.0.0/24\n[Peer]\nAllowedIPs = 10.8.0.1/32\n"
    )
    options = bind(wireguard_config, url="http://10.9.0.1:7500")
    with pytest.raises(LimError, match="AllowedIPs"):
        validate.validate(options, "boot-update")


def test_tor_url_not_the_config_onion_is_refused(bind, tor_config):
    options = bind(tor_config, url="http://zzzzzzzzzzzzzzzz.onion:80")
    with pytest.raises(LimError, match=ONION):
        validate.validate(options, "boot-update")


def test_tor_direct_ip_url_is_refused(bind, tor_config):
    with pytest.raises(LimError, match="onion"):
        validate.validate(bind(tor_config, url="http://10.8.0.1:7500"), "boot-update")


@pytest.mark.parametrize(
    "relay",
    [
        "http://relay.example.org:7500",
        "http://user:pw@192.168.7.9:7500",
        "http://@192.168.7.9:7500",
        "http://192.168.7.10:7500",
        "http://[::1]:7500",
        "192.168.7.9",
    ],
)
def test_relay_url_must_be_the_literal_relay_ip_naming_flag_and_address(
    bind, wireguard_config, relay
):
    options = bind(wireguard_config, relay_url=relay)
    with pytest.raises(LimError) as caught:
        validate.validate(options, "boot-update")
    assert "--tang-relay-url" in str(caught.value)
    assert "192.168.7.9" in str(caught.value)


def test_relay_url_is_not_held_to_the_wireguard_allowed_ips(bind, wireguard_config):
    wireguard_config["relay_address"] = "172.16.0.5"
    validate.validate(bind(wireguard_config, relay_url="http://172.16.0.5:7500"), "boot-update")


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


def test_missing_advertisement_file_is_refused(bind, wireguard_config, tmp_path):
    options = bind(wireguard_config, adv=tmp_path / "missing.jws")
    with pytest.raises(LimError, match="--tang-adv"):
        validate.validate(options, "boot-update")


def test_binding_flags_are_refused_for_other_types(bind, wireguard_config):
    with pytest.raises(LimError, match="--type image or --type boot-update"):
        validate.validate(bind(wireguard_config), "single")


def test_remove_flag_needs_boot_update_and_excludes_binding(bind, wireguard_config):
    remove = TangOptions(None, None, None, None, None, remove=True)
    validate.validate(remove, "boot-update")
    with pytest.raises(LimError, match="--remove-tang-unlock"):
        validate.validate(remove, "image")
    with pytest.raises(LimError, match="--remove-tang-unlock"):
        validate.validate(bind(wireguard_config, remove=True), "boot-update")


def test_cli_parses_every_flag_and_refuses_a_bad_transport(wireguard_config, write_config):
    path = write_config(wireguard_config, 0o600)
    args = cli.build_parser().parse_args(
        [
            "--type",
            "image",
            "--tang-url",
            "http://10.8.0.1:7500",
            "--tang-transport",
            "wireguard",
            "--tang-transport-config",
            str(path),
            "--tang-adv",
            "adv.jws",
            "--tang-relay-url",
            "http://192.168.7.9:7500",
        ]
    )
    assert args.tang_transport == "wireguard"
    assert args.tang_transport_config == path
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["--tang-transport", "lan"])


def test_cli_exits_non_zero_naming_the_missing_flag_before_the_command_runs(monkeypatch, capsys):
    seen = []
    monkeypatch.setitem(cli.COMMANDS, "image", cli.Command(seen.append, "d", needs_root=False))
    argv = ["--type", "image", "--auto-confirm", "--tang-url", "http://10.8.0.1:7500"]
    with pytest.raises(SystemExit) as caught:
        cli.main(argv)
    assert caught.value.code == 1
    assert "--tang-transport" in capsys.readouterr().out
    assert seen == []
