import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

from lim import config

FIXTURES = Path(__file__).parents[3] / "fixtures"
INITCPIO = config.CONFIGURATION_PATH / "initcpio"
INITRAMFS_TOOLS = config.CONFIGURATION_PATH / "initramfs-tools"
TANG = config.CONFIGURATION_PATH / "tang"
TANG_PATHS = r"/(?:etc/lim|run/lim|var/lib/tor-tang|scripts/functions)"
INITCPIO_HOOK_PATHS = (
    r"/(?:tmp/net-|etc/resolv\.conf|usr/local/bin/busybox|var/lib/tor|etc/tor/onion)"
)
INITRAMFS_HOOK_PATHS = r"/(?:usr/share/initramfs-tools/|(?:usr/)?lib/\*/|etc/tor/initramfs-)"
PREMOUNT_PATHS = (
    r"/(?:scripts/functions|proc/cmdline|(?:run|tmp)/net-|etc/resolv\.conf|etc/tor-clock-floor"
    r"|usr/local/bin/busybox|var/lib/tor|etc/tor/onion)"
)
FUTURE_FLOOR = 4102444800


def _staged(source, root, paths):
    staged = root / source.name
    relocated = re.sub(paths, lambda match: f"{root}{match.group(0)}", source.read_text())
    staged.write_text(relocated)
    return staged


def _install_fixture(name, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(FIXTURES / name, destination)
    return destination


def _stub_busybox(root):
    busybox = _install_fixture("busybox", root / "usr/local/bin/busybox")
    busybox.chmod(0o755)
    return root / "busybox.log"


def _hostile_lease(directory, marker):
    directory.mkdir(parents=True)
    (directory / "net-eth0.conf").write_text(
        f"IPV4DNS0=1.2.3.4\nIPV4DNS1=0.0.0.0\nHOSTNAME=$(touch {marker})\n"
    )


def _run(shell, script, *arguments, **variables):
    subprocess.run(
        [shell, str(script), *map(str, arguments)],
        check=True,
        capture_output=True,
        env={**os.environ, **{key: str(value) for key, value in variables.items()}},
    )


@pytest.mark.usefixtures("quiet_signals")
@pytest.mark.parametrize("number", [signal.SIGHUP, signal.SIGINT, signal.SIGTERM])
def test_a_stopped_onion_key_generation_leaves_no_tor_and_no_work_folder(tmp_path, number):
    tor = _install_fixture("tor-starting.sh", tmp_path / "bin/tor")
    tor.chmod(0o755)
    work, pid_file = tmp_path / "work", tmp_path / "tor.pid"
    work.mkdir()
    environment = {
        "PATH": f"{tor.parent}:{os.environ['PATH']}",
        "TMPDIR": str(work),
        "TOR_PID_FILE": str(pid_file),
    }
    keygen = config.CONFIGURATION_PATH / "chroot/onion-keygen.sh"
    command = ["bash", str(keygen), str(tmp_path / "onion")]
    with subprocess.Popen(command, env=environment, start_new_session=True) as process:
        while not (pid_file.exists() and pid_file.read_text()):
            assert process.poll() is None
            time.sleep(0.01)
        os.killpg(process.pid, number)
        assert process.wait(10) == 1
    assert list(work.iterdir()) == []
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)


def _tang_over_tor(root, script):
    (root / "etc/lim/tor-auth").mkdir(parents=True)
    _staged(TANG / "transport.sh", root, TANG_PATHS).rename(root / "etc/lim/tang-transport.sh")
    (root / "etc/lim/tor-client-torrc").touch()
    (root / "etc/lim/tor-clock-floor").write_text("0\n")
    functions = _install_fixture("tang-tor/functions", root / "scripts/functions")
    return [str(functions), str(_staged(TANG / script, root, TANG_PATHS))]


@pytest.mark.parametrize("script", ["initcpio/hook", "initramfs-tools/premount"])
@pytest.mark.parametrize("shell", [["sh"], ["busybox", "sh"]], ids=" ".join)
def test_a_tor_without_a_network_does_not_hold_up_the_boot(tmp_path, shell, script):
    if shutil.which(shell[0]) is None:
        pytest.skip(f"needs {shell[0]}")
    tools, tor_log = FIXTURES / "tang-tor", tmp_path / "tor.log"
    booted = subprocess.run(
        [*shell, str(tools / "boot.sh"), *_tang_over_tor(tmp_path / "root", script)],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
        env={
            "PATH": f"{tools}:{os.environ['PATH']}",
            "TOR_LOG": str(tor_log),
            "IP_LOG": str(tmp_path / "ip.log"),
        },
    )
    assert "tor-client-torrc --RunAsDaemon 1" in tor_log.read_text()
    assert "transport is down" not in booted.stdout


class TestInitcpioHookHardening:
    def test_hook_resources_exist(self):
        for name in ("install", "hook", "torrc"):
            assert (INITCPIO / name).is_file()

    def test_install_bakes_the_dns_resolver(self, tmp_path):
        log = tmp_path / "binaries.log"
        _run("bash", FIXTURES / "initcpio/install.sh", INITCPIO / "install", BINARY_LOG=log)
        assert "/usr/lib/libnss_dns.so.2" in log.read_text().splitlines()

    def test_hook_parses_dhcp_leases_without_sourcing_them(self, tmp_path):
        root = tmp_path / "root"
        marker = tmp_path / "sourced"
        _hostile_lease(root / "tmp", marker)
        (root / "etc").mkdir()
        hook = _staged(INITCPIO / "hook", root, INITCPIO_HOOK_PATHS)

        _run("sh", FIXTURES / "initcpio/resolv.sh", hook)

        assert not marker.exists()
        assert (root / "etc/resolv.conf").read_text() == "nameserver 1.2.3.4\n"

    def test_hook_attempts_ntp_without_dhcp_dns(self, tmp_path):
        root = tmp_path / "root"
        (root / "etc").mkdir(parents=True)
        log = _stub_busybox(root)
        hook = _staged(INITCPIO / "hook", root, INITCPIO_HOOK_PATHS)

        _run("sh", FIXTURES / "initcpio/run-hook.sh", hook, BUSYBOX_LOG=log)

        assert any("ntpd -n -q -p pool.ntp.org" in line for line in log.read_text().splitlines())


class TestInitramfsToolsHookHardening:
    def test_hook_files_exist(self):
        for name in ("hook", "premount", "bottom", "torrc"):
            assert (INITRAMFS_TOOLS / name).is_file()

    def test_hook_bakes_dns_resolver_and_stamps_a_clock_floor(self, tmp_path):
        root = tmp_path / "root"
        (root / "usr/lib/aarch64-linux-gnu").mkdir(parents=True)
        (root / "usr/lib/aarch64-linux-gnu/libnss_dns.so.2").touch()
        onion = root / "etc/tor/initramfs-onion"
        onion.mkdir(parents=True)
        for key in ("hostname", "hs_ed25519_public_key", "hs_ed25519_secret_key"):
            (onion / key).touch()
        (root / "etc/tor/initramfs-torrc").touch()
        destdir = tmp_path / "dest"
        (destdir / "etc").mkdir(parents=True)
        log = tmp_path / "copied.log"
        _install_fixture(
            "initramfs-tools/hook-functions", root / "usr/share/initramfs-tools/hook-functions"
        )
        hook = _staged(INITRAMFS_TOOLS / "hook", root, INITRAMFS_HOOK_PATHS)

        _run("sh", FIXTURES / "initramfs-tools/hook.sh", destdir, hook, COPY_LOG=log)

        copied = log.read_text().splitlines()
        assert f"{root}/usr/lib/aarch64-linux-gnu/libnss_dns.so.2" in copied
        floor = int((destdir / "etc/tor-clock-floor").read_text())
        assert abs(floor - time.time()) < 60

    def test_premount_parses_leases_raises_clock_then_syncs_ntp(self, tmp_path):
        root = tmp_path / "root"
        marker = tmp_path / "sourced"
        _hostile_lease(root / "run", marker)
        (root / "etc").mkdir()
        (root / "etc/tor-clock-floor").write_text(f"{FUTURE_FLOOR}\n")
        (root / "proc").mkdir()
        (root / "proc/cmdline").write_text("console=tty1 tor_ntp=10.0.0.1 rootwait\n")
        _install_fixture("initramfs-tools/scripts-functions", root / "scripts/functions")
        log = _stub_busybox(root)
        premount = _staged(INITRAMFS_TOOLS / "premount", root, PREMOUNT_PATHS)

        _run("sh", premount, BUSYBOX_LOG=log)

        assert not marker.exists()
        assert (root / "etc/resolv.conf").read_text() == "nameserver 1.2.3.4\n"
        calls = log.read_text().splitlines()
        assert calls[0] == f"date -s @{FUTURE_FLOOR}"
        assert calls[1].endswith("ntpd -n -q -p 10.0.0.1")
