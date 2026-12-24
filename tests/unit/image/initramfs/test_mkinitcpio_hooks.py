import subprocess

import pytest

from lim import catalog
from lim.core.device import Device
from lim.core.errors import LimError
from lim.image.initramfs.mkinitcpio import LIBGCC, MkinitcpioBackend
from lim.image.initramfs.transport import TRANSPORT_HOOK, UNLOCK_HOOK
from lim.image.plan import ImagePlan
from lim.image.session import ImageSession

PLAIN = "HOOKS=(base netconf dropbear encryptssh filesystems)\n"
TOR = "HOOKS=(base netconf tor dropbear encryptssh filesystems)\n"
STOCK = "MODULES=()\nBINARIES=()\nHOOKS=(base udev filesystems)\n"
PI_4 = set(catalog.mkinitcpio_modules_by_rpi()["4"].split())


def _write(root, relative, text):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _contents(*paths):
    return [path.read_text() for path in paths]


def _as_bash_reads(*paths):
    show = 'printf "%s\\n" "${MODULES[@]}" -- "${BINARIES[@]}"\n'
    script = "\n".join([*_contents(*paths), show])
    done = subprocess.run(["bash"], input=script, capture_output=True, text=True, check=True)
    names = done.stdout.splitlines()
    return names[: names.index("--")], names[names.index("--") + 1 :]


def test_drop_in_that_adds_tor_is_detected(tmp_path):
    main = _write(tmp_path, "etc/mkinitcpio.conf", PLAIN)
    dropin = _write(tmp_path, "etc/mkinitcpio.conf.d/50-tor.conf", TOR)
    backend = MkinitcpioBackend()

    assert backend.tor_boot_enabled(tmp_path) is True
    backend.enable_tor_boot(tmp_path, tmp_path)
    assert _contents(main, dropin) == [PLAIN, TOR]


@pytest.mark.usefixtures("fake_runner")
def test_a_preset_with_a_file_of_its_own_gets_modules_and_hooks_there(tmp_path):
    main = _write(tmp_path, "etc/mkinitcpio.conf", STOCK)
    board = _write(tmp_path, "etc/board.conf", STOCK)
    preset = "PRESETS=('default')\ndefault_config=\"/etc/board.conf\"\n"
    _write(tmp_path, "etc/mkinitcpio.d/linux.preset", preset)
    plan = ImagePlan(distribution="arch", raspberry_pi_version="4", tor_unlock=True)
    MkinitcpioBackend().configure_initramfs(plan, tmp_path)
    assert main.read_text() == STOCK
    modules, binaries = _as_bash_reads(board)
    assert set(modules) >= PI_4
    assert binaries == [LIBGCC]
    assert MkinitcpioBackend().tor_boot_enabled(tmp_path) is True


@pytest.mark.usefixtures("fake_runner")
@pytest.mark.parametrize("own", ["MODULES=(vc4)", "declare -a MODULES=(vc4)", "MODULES='vc4 x'"])
def test_modules_go_to_the_drop_in_that_sets_them_last(tmp_path, own):
    main = _write(tmp_path, "etc/mkinitcpio.conf", STOCK)
    board = _write(tmp_path, "etc/mkinitcpio.conf.d/90-board.conf", f"{own}\nBINARIES=(fsck)")
    presets = "PRESETS=(default fallback)\nfallback_config=/etc/mkinitcpio.conf\n"
    _write(tmp_path, "etc/mkinitcpio.d/linux.preset", presets)
    MkinitcpioBackend().configure_initramfs(ImagePlan(raspberry_pi_version="4"), tmp_path)
    modules, binaries = _as_bash_reads(main, board)
    assert set(modules) >= PI_4 | {"vc4"}
    assert binaries == ["fsck", LIBGCC]
    assert set(_as_bash_reads(main)[0]) >= PI_4


def test_a_preset_that_names_a_missing_file_is_a_clear_failure(tmp_path):
    _write(tmp_path, "etc/mkinitcpio.conf", PLAIN)
    preset = "PRESETS=('default')\ndefault_config=\"/etc/missing.conf\"\n"
    _write(tmp_path, "etc/mkinitcpio.d/linux.preset", preset)
    with pytest.raises(LimError, match=r"missing\.conf"):
        MkinitcpioBackend().configure_initramfs(ImagePlan(distribution="arch"), tmp_path)


@pytest.mark.usefixtures("fake_runner")
def test_fstab_names_the_file_system_and_crypttab_the_container(tmp_path):
    fstab = _write(tmp_path, "etc/fstab", "UUID=LUKS-UUID  / ext4  defaults  0  1\n")
    crypttab = _write(tmp_path, "etc/crypttab", "")
    session = ImageSession(Device("sda"))
    session.root_partition_uuid, session.root_mapper_name = "LUKS-UUID", "cryptroot"
    plan = ImagePlan(distribution="arch", root_filesystem="ext4")
    MkinitcpioBackend().register_encrypted_root(plan, session, tmp_path)
    assert fstab.read_text().split()[:2] == ["/dev/mapper/cryptroot", "/"]
    assert crypttab.read_text().split()[:2] == ["cryptroot", "UUID=LUKS-UUID"]


def test_a_hook_that_stands_there_twice_is_removed_twice(tmp_path):
    names = f"base {TRANSPORT_HOOK} dropbear '{TRANSPORT_HOOK}' {UNLOCK_HOOK} encryptssh"
    kept = f"# {TRANSPORT_HOOK} was here"
    main = _write(tmp_path, "etc/mkinitcpio.conf", f"HOOKS=({names} {kept}\n)\n")
    MkinitcpioBackend().disable_tang_transport(tmp_path)
    assert main.read_text() == f"HOOKS=(base dropbear encryptssh {kept}\n)\n"


def test_later_drop_in_in_version_order_wins(tmp_path):
    main = _write(tmp_path, "etc/mkinitcpio.conf", TOR)
    earlier = _write(tmp_path, "etc/mkinitcpio.conf.d/9-tor.conf", TOR)
    later = _write(tmp_path, "etc/mkinitcpio.conf.d/10-plain.conf", PLAIN)
    backend = MkinitcpioBackend()

    assert backend.tor_boot_enabled(tmp_path) is False
    backend.enable_tor_boot(tmp_path, tmp_path)
    assert _contents(main, earlier, later) == [TOR, TOR, TOR]


def test_preset_all_config_ignores_drop_ins(tmp_path):
    main = _write(tmp_path, "etc/mkinitcpio.conf", TOR)
    dropin = _write(tmp_path, "etc/mkinitcpio.conf.d/50-tor.conf", TOR)
    custom = _write(tmp_path, "etc/mkinitcpio-custom.conf", PLAIN)
    _write(
        tmp_path,
        "etc/mkinitcpio.d/linux.preset",
        "ALL_config='/etc/mkinitcpio-custom.conf'\nPRESETS=('default' 'fallback')\n",
    )
    backend = MkinitcpioBackend()

    assert backend.tor_boot_enabled(tmp_path) is False
    backend.enable_tor_boot(tmp_path, tmp_path)
    assert _contents(main, dropin, custom) == [TOR, TOR, TOR]


def test_presets_that_disagree_are_refused(tmp_path):
    main = _write(tmp_path, "etc/mkinitcpio.conf", TOR)
    custom = _write(tmp_path, "etc/mkinitcpio-custom.conf", PLAIN)
    _write(
        tmp_path,
        "etc/mkinitcpio.d/linux.preset",
        "PRESETS=('default' 'fallback')\ndefault_config=\"/etc/mkinitcpio-custom.conf\"\n",
    )
    backend = MkinitcpioBackend()

    for action in (backend.tor_boot_enabled, lambda root: backend.enable_tor_boot(root, root)):
        with pytest.raises(LimError, match="disagree") as error:
            action(tmp_path)
        assert str(main) in str(error.value)
        assert str(custom) in str(error.value)
    assert _contents(main, custom) == [TOR, PLAIN]


def test_drop_ins_follow_gnu_version_order(tmp_path):
    main = _write(tmp_path, "etc/mkinitcpio.conf", PLAIN)
    tilde = _write(tmp_path, "etc/mkinitcpio.conf.d/50-tor~1.conf", TOR)
    plain = _write(tmp_path, "etc/mkinitcpio.conf.d/50-tor.conf", PLAIN)
    backend = MkinitcpioBackend()

    assert backend.tor_boot_enabled(tmp_path) is False
    assert backend.boot_config_paths(tmp_path) == ("etc/mkinitcpio.conf.d/50-tor.conf",)
    backend.enable_tor_boot(tmp_path, tmp_path)
    assert _contents(main, tilde, plain) == [PLAIN, TOR, TOR]


def test_empty_preset_config_falls_back_to_default_sources(tmp_path):
    _write(tmp_path, "etc/mkinitcpio.conf", PLAIN)
    _write(tmp_path, "etc/mkinitcpio.conf.d/50-tor.conf", TOR)
    _write(
        tmp_path,
        "etc/mkinitcpio.d/linux.preset",
        "ALL_config=''\ndefault_config=\"\"\nPRESETS=('default' 'fallback')\n",
    )

    assert MkinitcpioBackend().tor_boot_enabled(tmp_path) is True


def test_drop_in_name_with_a_carriage_return_is_read(tmp_path):
    _write(tmp_path, "etc/mkinitcpio.conf", PLAIN)
    _write(tmp_path, "etc/mkinitcpio.conf.d/50-tor\r.conf", TOR)

    assert MkinitcpioBackend().tor_boot_enabled(tmp_path) is True


@pytest.mark.parametrize("config", ["/boot/custom.conf", "/boot/firmware/custom.conf"])
def test_preset_config_on_the_boot_partition_is_refused(tmp_path, config):
    _write(tmp_path, "etc/mkinitcpio.conf", PLAIN)
    custom = _write(tmp_path, config.lstrip("/"), TOR)
    _write(tmp_path, "etc/mkinitcpio.d/linux.preset", f"PRESETS=(default)\nALL_config='{config}'\n")
    backend = MkinitcpioBackend()

    for action in (backend.tor_boot_enabled, lambda root: backend.enable_tor_boot(root, root)):
        with pytest.raises(LimError, match="boot partition"):
            action(tmp_path)
    assert _contents(custom) == [TOR]


@pytest.mark.parametrize(
    "mutation",
    [
        "HOOKS+=(tor)",
        "HOOKS[2]=tor",
        "unset HOOKS",
        "unset -v -- HOOKS",
        "declare -a HOOKS=(base tor dropbear)",
        "readonly HOOKS=(base tor dropbear)",
        "export HOOKS",
    ],
)
def test_hooks_mutation_is_refused_naming_the_line(tmp_path, mutation):
    main = _write(tmp_path, "etc/mkinitcpio.conf", TOR)
    dropin = _write(tmp_path, "etc/mkinitcpio.conf.d/50-tor.conf", f"{PLAIN}{mutation}\n")
    backend = MkinitcpioBackend()

    for action in (backend.tor_boot_enabled, lambda root: backend.enable_tor_boot(root, root)):
        with pytest.raises(LimError, match=f"{dropin}:2"):
            action(tmp_path)
    assert _contents(main, dropin) == [TOR, f"{PLAIN}{mutation}\n"]


@pytest.mark.parametrize(
    ("hooks", "left"),
    [
        (
            "base lim-tang-transport dropbear 'lim-tang-unlock' encryptssh",
            "base dropbear encryptssh",
        ),
        ("base dropbear encryptssh\n  lim-tang-unlock", "base dropbear encryptssh\n  "),
        ("base lim-tang-transport\\\n  dropbear", "base \\\n  dropbear"),
        ("base dropbear lim-tang-unlock\\\n\\\n", "base dropbear \\\n\\\n"),
        ("base lim-tang-transport\\\n-old dropbear", None),
        ("base dropbear # lim-tang-transport\n encryptssh", None),
        ("base dropbear encryptssh", None),
    ],
)
def test_disabling_the_tang_transport_takes_only_its_active_hooks_out(tmp_path, hooks, left):
    conf = _write(tmp_path, "etc/mkinitcpio.conf", f"HOOKS=({hooks})\nMODULES=()\n")

    MkinitcpioBackend().disable_tang_transport(tmp_path)
    assert conf.read_text() == f"HOOKS=({hooks if left is None else left})\nMODULES=()\n"


def test_preset_with_a_shell_expansion_is_refused(tmp_path):
    _write(tmp_path, "etc/mkinitcpio.conf", TOR)
    _write(
        tmp_path,
        "etc/mkinitcpio.d/linux.preset",
        'PRESETS=(default)\nALL_config="$CONFIG"\n',
    )
    with pytest.raises(LimError, match="shell expansion"):
        MkinitcpioBackend().tor_boot_enabled(tmp_path)
