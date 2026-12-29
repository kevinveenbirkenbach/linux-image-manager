import hashlib
import itertools
import json
import os
import signal
import sys
from pathlib import Path

from lim.core import device as device_module
from lim.core import system
from lim.core.device import Device
from lim.core.errors import LimError
from lim.image.initramfs import keygen
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.initramfs.update import backup
from lim.image.initramfs.update import run as boot_update
from lim.image.initramfs.update.options import BootUpdateOptions
from lim.image.security import unlock
from lim.image.security.tang import hashes
from lim.image.security.tang.options import NO_TANG
from lim.image.session import ImageSession
from tests._keys import SECOND_KEY
from tests.unit.image.tang.tamper.conftest import watch_image

OLD_KEY = "ssh-ed25519 AAAAold old@host"
NEW_KEY = SECOND_KEY.strip()
HOST_KEY = "ecdsa-sha2-nistp256 AAAAE2VjZHNh"
DISK_UUID = "disk-a"
KEPT_ONION = f"{'keep':a<56}.onion"


def make_options(**flags):
    values = {
        "check": False,
        "add_tor_unlock": False,
        "authorized_keys": (),
        "replace_authorized_keys": False,
        "rotate_onion": False,
        "rotate_host_keys": False,
        "rotate_system_host_keys": False,
        "unlock_target": None,
        "accept_boot_files": (),
        "auto_confirm": False,
    }
    return BootUpdateOptions(**{**values, **flags})


def plugged_device(monkeypatch, mount_folders):
    monkeypatch.setattr(system, "is_root", lambda: True)
    monkeypatch.setattr(device_module, "select_unmounted_device", lambda: Device("sda"))
    monkeypatch.setattr(boot_update.ImageSession, "make_working_folder", lambda _self: None)
    monkeypatch.setattr(boot_update.ImageSession, "make_mount_folders", mount_folders)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def signal_before(monkeypatch, owner, name, number):
    original = getattr(owner, name)

    def step(*args, **options):
        os.kill(os.getpid(), number)
        return original(*args, **options)

    monkeypatch.setattr(owner, name, step)


def signal_after(monkeypatch, owner, name, number):
    original = getattr(owner, name)

    def step(*args, **options):
        original(*args, **options)
        os.kill(os.getpid(), number)

    monkeypatch.setattr(owner, name, step)


class _StopAtLine:
    def __init__(self, code, line):
        self.code, self.left = code, line

    def __call__(self, frame, event, _arg):
        if frame.f_code is not self.code:
            return None
        if event == "line":
            self.left -= 1
            if self.left == 0:
                os.kill(os.getpid(), signal.SIGINT)
        return self


def stopped_at_every_line(function, step):
    for line in itertools.count(1):
        stop = _StopAtLine(function.__code__, line)
        sys.settrace(stop)
        try:
            ended = ended_by(step)
        finally:
            sys.settrace(None)
        if stop.left > 0:
            return
        yield ended


def stop_handlers():
    return {signal.getsignal(number) for number in system.STOP_SIGNALS}


def handlers_at(monkeypatch, owner, name, word):
    original = getattr(owner, name)
    seen = []

    def step(cmd, **options):
        if word in cmd:
            seen.append(stop_handlers())
        return original(cmd, **options)

    monkeypatch.setattr(owner, name, step)
    return seen


def ended_by(step):
    try:
        step()
    except (LimError, KeyboardInterrupt) as exc:
        return type(exc)
    return None


def writes_images(backend, session, run):
    def rebuild(root):
        images = backend.initramfs_images(root, session.boot_mount_path)
        written = {image: image.stat().st_mtime_ns for image in images}
        run(root)
        bind = Path(session.boot_bind_target())
        for image, before in written.items():
            os.utime(image, ns=(before + 1, before + 1))
            if not image.parent.samefile(bind):
                (bind / image.name).write_bytes(image.read_bytes())

    return rebuild


def build_image(tmp_path, backend):
    session = ImageSession(Device("sda"))
    session.root_mount_path = tmp_path / "root"
    session.boot_mount_path = tmp_path / "boot"
    session.root_partition_uuid = DISK_UUID
    root = session.root_mount_path
    for directory in ("etc/initramfs-tools", "boot", "etc/ssh", keygen.ONION_STAGING_DIR):
        (root / directory).mkdir(parents=True)
    session.boot_mount_path.mkdir()
    (session.boot_mount_path / "cmdline.txt").write_text("root=/dev/mapper/x tor_ntp=1.1.1.1\n")
    (session.boot_mount_path / "initramfs8").write_bytes(b"old initramfs")
    os.utime(session.boot_mount_path / "initramfs8", ns=(1, 1))
    backend.rebuild_initramfs = writes_images(backend, session, backend.rebuild_initramfs)
    (root / "etc/hostname").write_text("pi\n")
    (root / "etc/crypttab").write_text("x UUID=1 none luks,initramfs\n")
    (root / "etc/fstab").write_text("/dev/mapper/x / ext4 defaults 0 1\n")
    (root / keygen.ONION_STAGING_DIR / "hostname").write_text(f"{KEPT_ONION}\n")
    for source, target, _ in backend.tor_files(root):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
    keys = backend.authorized_keys_path(root)
    keys.parent.mkdir(parents=True, exist_ok=True)
    keys.write_text(f"{OLD_KEY}\n")
    return session


def stub_new_onion(monkeypatch, address):
    def generate(root):
        hostname = root / keygen.ONION_STAGING_DIR / "hostname"
        if not hostname.is_file():
            hostname.parent.mkdir(parents=True, exist_ok=True)
            hostname.write_text(f"{address}\n")
        return hostname.read_text().strip()

    monkeypatch.setattr(keygen, "generate_onion_keys", generate)


def new_key_file(tmp_path):
    path = tmp_path / "new.pub"
    path.write_text(f"{NEW_KEY}\n")
    return path


def image_with_new_key(tmp_path):
    backend = InitramfsToolsBackend()
    session = build_image(tmp_path, backend)
    keys = backend.authorized_keys_path(session.root_mount_path)
    return backend, session, keys, new_key_file(tmp_path)


def mkinitcpio_image(tmp_path):
    backend = MkinitcpioBackend()
    session = build_image(tmp_path, InitramfsToolsBackend())
    root = session.root_mount_path
    (root / "etc/mkinitcpio.conf").write_text("HOOKS=(base netconf tor dropbear encryptssh)\n")
    for source, target, _ in backend.tor_files(root):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
    (session.boot_mount_path / "initramfs-linux.img").write_bytes(b"old initramfs")
    backend.rebuild_initramfs = writes_images(backend, session, backend.rebuild_initramfs)
    return backend, session


def recorded_image(tmp_path, home, key):
    backend = InitramfsToolsBackend()
    session = build_image(tmp_path, backend)
    unlock.save_record(home, os.getuid(), os.getgid(), "pi", {"target": KEPT_ONION, "key": key})
    return backend, session


WATCHED_BOOT_DIR = Path("/boot/firmware")


class WatchedImage:
    def __init__(self, tmp_path, home, monkeypatch):
        self.backend, self.session = recorded_image(tmp_path, home, "/k")
        self.home = home
        self.root = self.session.root_mount_path
        self.boot = self.session.boot_mount_path
        self.hash_file = watch_image(self.root, WATCHED_BOOT_DIR)
        (self.boot / "config.txt").write_bytes(b"auto_initramfs=1\n")
        (self.boot / "kernel8.img").write_bytes(b"kernel v1")
        hashes.write(self.hash_file, hashes.hash_boot_dir(self.boot))
        rebuild = writes_images(self.backend, self.session, self._rebuild)
        monkeypatch.setattr(self.backend, "rebuild_initramfs", rebuild)

    def _rebuild(self, _root):
        (self.boot / "initramfs8").write_bytes(b"initramfs rebuilt by lim")

    def stored(self):
        return hashes.read(self.hash_file)

    def current(self):
        return hashes.hash_boot_dir(self.boot)

    def update(self, *accepted):
        named = tuple(WATCHED_BOOT_DIR / name for name in accepted)
        options = make_options(accept_boot_files=named)
        boot_update.update_image(options, self.session, self.backend, NO_TANG)

    def backed_up(self):
        return (self.home / backup.BACKUPS_SUBPATH).exists()

    def record(self):
        return json.loads((unlock.records_dir(self.home) / "pi.json").read_text())
