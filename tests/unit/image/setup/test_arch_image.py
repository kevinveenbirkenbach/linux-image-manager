import os
import signal
import time
from pathlib import Path

import pytest

from lim import catalog
from lim.core import fsutil, system
from lim.core.device import PluggedDisk
from lim.core.errors import LimError
from lim.image import session as image_session
from lim.image.acquire import transfer
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.initramfs.mkinitcpio_hooks import replace_hooks
from lim.image.plan import ImagePlan
from lim.image.session import ImageSession

BUSYBOX_DEFAULT = (
    "HOOKS=(base udev autodetect microcode modconf kms keyboard keymap consolefont "
    "block filesystems fsck)\n"
)
SYSTEMD_DEFAULT = (
    "HOOKS=(base systemd autodetect microcode modconf kms keyboard sd-vconsole "
    "block filesystems fsck)\n"
)
UNLOCK_HOOKS = [
    *("base", "udev", "autodetect", "microcode", "modconf", "kms", "keyboard", "keymap"),
    *("consolefont", "block", "sleep", "netconf", "tor", "dropbear", "encryptssh"),
    *("filesystems", "fsck"),
]
END_AGENT = ["gpgconf", "--homedir", "/etc/pacman.d/gnupg", "--kill", "all"]
HANG_SECONDS = 20
CHROOT_STAND_INS = Path(__file__).parents[3] / "fixtures/chroot"


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setattr(fsutil, "may_be_mounted", lambda _path: True)
    session = ImageSession(PluggedDisk("sda", "plugged"))
    session.working_folder = tmp_path
    session.boot_mount_path = tmp_path / "boot"
    session.root_mount_path = tmp_path / "root"
    (session.root_mount_path / "etc").mkdir(parents=True)
    return session


def _conf(root, hooks):
    path = root / "etc/mkinitcpio.conf"
    path.write_text(f"MODULES=()\nBINARIES=()\n# HOOKS=(base)\n{hooks}")
    return path


def _running(monkeypatch, *listings):
    remaining = list(listings)
    monkeypatch.setattr(
        system,
        "processes_rooted_in",
        lambda _root: remaining.pop(0) if len(remaining) > 1 else remaining[0],
    )
    return remaining


def test_clean_up_waits_for_the_end_of_the_agent_before_it_unmounts(
    session, fake_runner, monkeypatch
):
    session.mount_chroot_binds()
    remaining = _running(monkeypatch, [7], [7], [7], [])
    session.destructor()
    assert remaining == [[]]
    [ended] = fake_runner.find("gpgconf")
    assert ended == ["chroot", str(session.root_mount_path), *END_AGENT]
    umounts = fake_runner.find("umount")
    assert fake_runner.commands().index(ended) < fake_runner.commands().index(umounts[0])
    assert umounts[-1][-1] == str(session.boot_mount_path)


@pytest.fixture
def chroot_runs(monkeypatch, tmp_path):
    def _chroot_runs(chroot):
        (tmp_path / "chroot").symlink_to(CHROOT_STAND_INS / chroot)
        path = f"{tmp_path}:{CHROOT_STAND_INS / 'bin'}:{os.environ['PATH']}"
        monkeypatch.setenv("PATH", path)

    return _chroot_runs


def test_an_interrupt_stops_neither_lim_nor_the_end_of_the_agent(
    session, chroot_runs, monkeypatch, tmp_path
):
    ended = tmp_path / "ended"
    monkeypatch.setenv("LIM_TEST_PID", str(os.getpid()))
    monkeypatch.setenv("AGENT_ENDED", str(ended))
    chroot_runs("interrupting.sh")
    monkeypatch.setattr(
        image_session.time, "sleep", lambda _seconds: os.kill(os.getpid(), signal.SIGINT)
    )
    _running(monkeypatch, [7], [7], [])
    signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        session.destructor()
    except KeyboardInterrupt:
        pytest.fail("the interrupt reached lim")
    assert ended.read_text() == "agent\n"
    assert signal.getsignal(signal.SIGINT) == signal.default_int_handler


def test_clean_up_ends_a_program_of_the_image_that_hangs(session, chroot_runs, monkeypatch):
    monkeypatch.setenv("HANG_SECONDS", str(HANG_SECONDS))
    chroot_runs("hanging.sh")
    monkeypatch.setattr(image_session, "AGENT_EXIT_SECONDS", 0.2)
    _running(monkeypatch, [7], [])
    started = time.monotonic()
    session._end_pacman_agent()
    assert time.monotonic() - started < HANG_SECONDS


def test_clean_up_goes_on_when_the_agent_does_not_end(session, fake_runner, monkeypatch):
    monkeypatch.setattr(image_session, "AGENT_EXIT_SECONDS", 0)
    _running(monkeypatch, [7])
    fake_runner.failures.add("gpgconf")
    session.destructor()
    assert fake_runner.find("umount", str(session.root_mount_path))


def test_clean_up_runs_no_program_of_an_image_that_nothing_ran_in(session, fake_runner):
    (session.root_mount_path / "etc/pacman.d/gnupg").mkdir(parents=True)
    session.mount_chroot_binds()
    session.destructor()
    assert fake_runner.find("chroot") == []


def test_processes_are_found_by_their_root_folder(tmp_path):
    assert os.getpid() in system.processes_rooted_in(Path("/"))
    assert system.processes_rooted_in(tmp_path) == []


def test_arch_transfer_names_the_boot_partition_by_uuid(session, fake_runner, tmp_path):
    fake_runner.outputs["-s UUID"] = "BOOT-UUID"
    fstab = session.root_mount_path / "etc/fstab"
    fstab.write_text("# comment\n/dev/mmcblk0p1  /boot   vfat    defaults        0       0\n")
    (session.root_mount_path / "boot").mkdir()
    plan = ImagePlan(distribution="arch", image_name="arch.tar.gz", root_filesystem="ext4")
    plan.image_folder = tmp_path
    transfer.transfer_arch_image(plan, session)
    assert fstab.read_text().splitlines()[1].split() == [
        "UUID=BOOT-UUID",
        "/boot",
        "vfat",
        "defaults",
        "0",
        "0",
    ]


@pytest.mark.usefixtures("fake_runner")
@pytest.mark.parametrize("stock", [BUSYBOX_DEFAULT, SYSTEMD_DEFAULT, "HOOKS=(base\n  systemd)\n"])
def test_remote_unlock_hooks_replace_whatever_the_image_ships(tmp_path, stock):
    (tmp_path / "etc").mkdir()
    path = _conf(tmp_path, stock)
    plan = ImagePlan(distribution="arch", raspberry_pi_version="4", tor_unlock=True)
    MkinitcpioBackend().configure_initramfs(plan, tmp_path)
    content = path.read_text()
    assert "# HOOKS=(base)\n" in content
    assert content.rsplit("HOOKS=(", 1)[1].split(")", 1)[0].split() == UNLOCK_HOOKS


@pytest.mark.usefixtures("fake_runner")
def test_every_driver_listed_for_the_board_is_named_in_the_initramfs(tmp_path, monkeypatch):
    drivers = {"4": "made-up-mac? made-up-phy", "5": "of-another-board"}
    monkeypatch.setattr(catalog, "mkinitcpio_modules_by_rpi", lambda: drivers)
    (tmp_path / "etc").mkdir()
    path = _conf(tmp_path, SYSTEMD_DEFAULT)
    plan = ImagePlan(distribution="arch", raspberry_pi_version="4", tor_unlock=True)
    MkinitcpioBackend().configure_initramfs(plan, tmp_path)
    modules = path.read_text().rsplit("MODULES=(", 1)[1].split(")", 1)[0].split()
    assert {"made-up-mac?", "made-up-phy"} <= set(modules)
    assert "of-another-board" not in modules


@pytest.mark.parametrize(
    ("hooks", "reason"),
    [
        ("HOOKS=(base netconf tor dropbear encryptssh)\n", "already has the dropbear hook"),
        ("", "No active HOOKS array"),
        ('HOOKS=(base "$EXTRA")\n', "plain hook names"),
    ],
)
def test_a_config_lim_cannot_use_stays_as_it_is(tmp_path, hooks, reason):
    (tmp_path / "etc").mkdir()
    path = _conf(tmp_path, hooks)
    before = path.read_text()
    with pytest.raises(LimError, match=reason):
        MkinitcpioBackend().configure_initramfs(ImagePlan(raspberry_pi_version="4"), tmp_path)
    assert path.read_text() == before


def test_hooks_of_a_drop_in_are_the_ones_replaced(tmp_path):
    (tmp_path / "etc/mkinitcpio.conf.d").mkdir(parents=True)
    main = _conf(tmp_path, BUSYBOX_DEFAULT)
    before = main.read_text()
    drop_in = tmp_path / "etc/mkinitcpio.conf.d/board.conf"
    drop_in.write_text(SYSTEMD_DEFAULT)
    replace_hooks(tmp_path, "base udev")
    assert drop_in.read_text() == "HOOKS=(base udev)\n"
    assert main.read_text() == before


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("HOOKS=(base # was (systemd)\n  block)\nFILES=()\n", "HOOKS=(base udev)\nFILES=()\n"),
        ("HOOKS=(# (busybox)\n  base)\n", "HOOKS=(base udev)\n"),
        ("HOOKS=(base a#b) # c\nFILES=()\n", "HOOKS=(base udev) # c\nFILES=()\n"),
        ("HOOKS=(\"base\" 'block')\n", "HOOKS=(base udev)\n"),
    ],
    ids=["comment with a parenthesis", "comment at the start", "no comment", "quoted names"],
)
def test_the_array_ends_where_bash_ends_it(tmp_path, before, after):
    (tmp_path / "etc").mkdir()
    path = _conf(tmp_path, before)
    replace_hooks(tmp_path, "base udev")
    assert path.read_text().endswith(f"# HOOKS=(base)\n{after}")


@pytest.mark.parametrize(
    "word",
    [
        *("$(echo block)", "block\\)", '"block)"', "`echo block`"),
        *('"a #b"', "a\\ #b", "a#$(echo b)", "); HOOKS=(systemd"),
    ],
)
def test_an_array_that_only_bash_can_read_is_refused(tmp_path, word):
    (tmp_path / "etc").mkdir()
    path = _conf(tmp_path, f"HOOKS=(base {word} fsck)\nCOMPRESSION=zstd\nFILES=(/etc/keep)\n")
    before = path.read_text()
    with pytest.raises(LimError, match="Cannot"):
        replace_hooks(tmp_path, "base udev")
    assert path.read_text() == before


@pytest.mark.parametrize("hooks", ["", "HOOKS=(base # no end)\n"])
def test_an_image_without_hooks_is_refused(tmp_path, hooks):
    (tmp_path / "etc").mkdir()
    _conf(tmp_path, hooks)
    with pytest.raises(LimError, match="No active HOOKS array"):
        replace_hooks(tmp_path, "base udev")
