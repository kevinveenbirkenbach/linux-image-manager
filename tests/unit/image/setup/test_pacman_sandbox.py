import platform
import struct
from pathlib import Path

import pytest

from lim.core import system, ui
from lim.image import raspberry
from lim.image.plan import ImagePlan
from lim.packages import install_packages

HELP_OF_PACMAN_7 = "      --disable-sandbox\n                       disables all sandbox features\n"
HELP_OF_PACMAN_7_1 = f"{HELP_OF_PACMAN_7}      --disable-sandbox-filesystem\n"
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


def _pacman_calls(fake_runner):
    return [call[4:] for call in fake_runner.commands() if "--noconfirm" in call]


@pytest.mark.parametrize(
    ("build", "flags"),
    [
        (("x86_64", WITH_LANDLOCK, HELP_OF_PACMAN_7_1), ["--disable-sandbox"]),
        (("aarch64", WITH_LANDLOCK, HELP_OF_PACMAN_7_1), []),
        (("aarch64", "capability", HELP_OF_PACMAN_7_1), ["--disable-sandbox-filesystem"]),
        (("aarch64", None, HELP_OF_PACMAN_7_1), ["--disable-sandbox-filesystem"]),
        (("aarch64", "capability", HELP_OF_PACMAN_7), ["--disable-sandbox"]),
        (("x86_64", WITH_LANDLOCK, ""), []),
        (("aarch64", "capability", ""), []),
    ],
    ids=[
        "emulated",
        "native",
        "Pi kernel without Landlock",
        "no list",
        "Pi kernel and pacman 7.0",
        "emulated pacman without a sandbox",
        "native pacman without a sandbox",
    ],
)
def test_pacman_keeps_its_sandbox_wherever_it_works(arch_root, fake_runner, host, build, flags):
    machine, security_modules, help_text = build
    host(machine, security_modules)
    fake_runner.outputs["pacman -Sh"] = help_text
    install_packages("arch", arch_root, "tor")
    raspberry._update_system(ImagePlan(distribution="arch"), arch_root)
    assert _pacman_calls(fake_runner) == [
        ["pacman", "--noconfirm", *flags, "-Sy", "--needed", "tor"],
        ["pacman", "--noconfirm", *flags, "-Syyu"],
    ]


def test_a_running_system_is_never_taken_for_an_emulated_image(fake_runner, host):
    host("armv6l", WITH_LANDLOCK)
    fake_runner.outputs["pacman -Sh"] = HELP_OF_PACMAN_7_1
    install_packages("arch", Path("/"), "tor")
    assert _pacman_calls(fake_runner) == [["pacman", "--noconfirm", "-Sy", "--needed", "tor"]]
