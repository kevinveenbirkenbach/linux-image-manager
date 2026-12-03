import re
import subprocess
import time

from lim import config

INITCPIO = config.CONFIGURATION_PATH / "initcpio"
INITRAMFS_TOOLS = config.CONFIGURATION_PATH / "initramfs-tools"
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


def _stub_busybox(root):
    log = root / "busybox.log"
    busybox = root / "usr/local/bin/busybox"
    busybox.parent.mkdir(parents=True)
    busybox.write_text(f'#!/bin/sh\necho "$*" >> {log}\n')
    busybox.chmod(0o755)
    return log


def _hostile_lease(directory, marker):
    directory.mkdir(parents=True)
    (directory / "net-eth0.conf").write_text(
        f"IPV4DNS0=1.2.3.4\nIPV4DNS1=0.0.0.0\nHOSTNAME=$(touch {marker})\n"
    )


def _shell(script, shell):
    subprocess.run([shell, "-c", script], check=True, capture_output=True)


class TestInitcpioHookHardening:
    def test_hook_resources_exist(self):
        for name in ("install", "hook", "torrc"):
            assert (INITCPIO / name).is_file()

    def test_install_bakes_the_dns_resolver(self, tmp_path):
        log = tmp_path / "binaries.log"
        install = INITCPIO / "install"
        _shell(
            f'add_binary() {{ echo "$1" >> {log}; }}; add_file() {{ :; }}; '
            f"add_runscript() {{ :; }}; . {install}; build",
            "bash",
        )
        assert "/usr/lib/libnss_dns.so.2" in log.read_text().splitlines()

    def test_hook_parses_dhcp_leases_without_sourcing_them(self, tmp_path):
        root = tmp_path / "root"
        marker = tmp_path / "sourced"
        _hostile_lease(root / "tmp", marker)
        (root / "etc").mkdir()
        hook = _staged(INITCPIO / "hook", root, INITCPIO_HOOK_PATHS)

        _shell(f". {hook}; _tor_write_resolv_conf", "sh")

        assert not marker.exists()
        assert (root / "etc/resolv.conf").read_text() == "nameserver 1.2.3.4\n"

    def test_hook_attempts_ntp_without_dhcp_dns(self, tmp_path):
        root = tmp_path / "root"
        (root / "etc").mkdir(parents=True)
        log = _stub_busybox(root)
        hook = _staged(INITCPIO / "hook", root, INITCPIO_HOOK_PATHS)

        _shell(f"msg() {{ :; }}; tor() {{ :; }}; . {hook}; run_hook", "sh")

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
        functions = root / "usr/share/initramfs-tools/hook-functions"
        functions.parent.mkdir(parents=True)
        functions.write_text(f'copy_exec() {{ echo "$1" >> {log}; }}\n')
        hook = _staged(INITRAMFS_TOOLS / "hook", root, INITRAMFS_HOOK_PATHS)

        _shell(f"DESTDIR={destdir}; . {hook}", "sh")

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
        (root / "scripts").mkdir()
        (root / "scripts/functions").write_text(
            "log_begin_msg() { :; }; log_end_msg() { :; }; log_warning_msg() { :; }\n"
            "configure_networking() { :; }; tor() { :; }\n"
        )
        log = _stub_busybox(root)
        premount = _staged(INITRAMFS_TOOLS / "premount", root, PREMOUNT_PATHS)

        _shell(f". {premount}", "sh")

        assert not marker.exists()
        assert (root / "etc/resolv.conf").read_text() == "nameserver 1.2.3.4\n"
        calls = log.read_text().splitlines()
        assert calls[0] == f"date -s @{FUTURE_FLOOR}"
        assert calls[1].endswith("ntpd -n -q -p 10.0.0.1")
