import platform
import struct
from pathlib import Path

import pytest

from lim.core import system, ui
from lim.image import raspberry
from lim.image.plan import ImagePlan
from lim.packages import install_packages

ONE_OPTION = ("--disable-sandbox",)
BOTH_OPTIONS = (*ONE_OPTION, "--disable-sandbox-filesystem")
WITH_LANDLOCK = "capability,landlock,bpf"
AARCH64_ELF = b"\x7fELF\x02\x01\x01".ljust(16, b"\0") + struct.pack("<HH", 2, 183)


@pytest.fixture
def arch_root(tmp_path):
    env = tmp_path / "usr/bin/env"
    env.parent.mkdir(parents=True)
    env.write_bytes(AARCH64_ELF.ljust(64, b"\0"))
    return tmp_path


@pytest.fixture
def host(tmp_path, monkeypatch):
    def _host(machine, security_modules):
        listing = tmp_path / "lsm"
        if security_modules is not None:
            listing.write_text(security_modules)
        monkeypatch.setattr(system, "SECURITY_MODULES", listing)
        monkeypatch.setattr(platform, "machine", lambda: machine)
        monkeypatch.setattr(ui, "confirm", lambda _question: True)

    return _host


def _takes(fake_runner, options):
    for option in options:
        fake_runner.success_by_fragment[f"pacman {option} -V"] = True


def _pacman_calls(fake_runner):
    return [call[4:] for call in fake_runner.commands() if "--noconfirm" in call]


@pytest.mark.parametrize(
    ("build", "flags"),
    [
        (("x86_64", WITH_LANDLOCK, BOTH_OPTIONS), ["--disable-sandbox"]),
        (("aarch64", WITH_LANDLOCK, BOTH_OPTIONS), []),
        (("aarch64", "capability", BOTH_OPTIONS), ["--disable-sandbox-filesystem"]),
        (("aarch64", None, BOTH_OPTIONS), ["--disable-sandbox-filesystem"]),
        (("aarch64", "capability", ONE_OPTION), ["--disable-sandbox"]),
        (("x86_64", WITH_LANDLOCK, ()), []),
        (("aarch64", "capability", ()), []),
    ],
    ids=[
        "emulated",
        "native",
        "Pi kernel without Landlock",
        "no list",
        "Pi kernel and pacman 7.0 or 7.1.0",
        "emulated pacman without a sandbox",
        "native pacman without a sandbox",
    ],
)
def test_pacman_keeps_its_sandbox_wherever_it_works(arch_root, fake_runner, host, build, flags):
    machine, security_modules, options = build
    host(machine, security_modules)
    _takes(fake_runner, options)
    install_packages("arch", arch_root, "tor")
    raspberry._update_system(ImagePlan(distribution="arch"), arch_root)
    assert _pacman_calls(fake_runner) == [
        ["pacman", "--noconfirm", *flags, "-Sy", "--needed", "tor"],
        ["pacman", "--noconfirm", *flags, "-Syyu"],
    ]
    assert len({tuple(call[:4]) for call in fake_runner.commands() if "pacman" in call}) == 1


def test_a_running_system_is_never_taken_for_an_emulated_image(fake_runner, host):
    host("armv6l", WITH_LANDLOCK)
    _takes(fake_runner, BOTH_OPTIONS)
    install_packages("arch", Path("/"), "tor")
    assert _pacman_calls(fake_runner) == [["pacman", "--noconfirm", "-Sy", "--needed", "tor"]]
