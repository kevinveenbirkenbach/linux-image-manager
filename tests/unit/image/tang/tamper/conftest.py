import errno
import hashlib
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

from lim.core.errors import LimError
from lim.image.security.tamper import command, records, transaction
from lim.image.security.tamper import settings as tamper_settings
from lim.image.security.tamper.records import Package
from lim.image.security.tamper.watcher import SENDER
from lim.image.security.tang import hashes

BOOT_DIR = Path("/boot/firmware")


TRY_LOCK = (
    "import fcntl, sys\n"
    "with open(sys.argv[1], 'a+b') as lock:\n"
    "    fcntl.lockf(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
    "    print('held', flush=True)\n"
    "    sys.stdin.read()\n"
)


def lock_holder(path):
    return subprocess.Popen(
        [sys.executable, "-c", TRY_LOCK, str(path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )


def could_lock(path):
    holder = lock_holder(path)
    return holder.communicate(b"")[0] == b"held\n"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def break_reading(monkeypatch, name):
    def broken_for(function):
        def reading(path, *args, **options):
            if Path(path).name == name:
                raise OSError(errno.EIO, "Input/output error", str(path))
            return function(path, *args, **options)

        return reading

    monkeypatch.setattr(Path, "open", broken_for(Path.open))
    monkeypatch.setattr(os, "scandir", broken_for(os.scandir))


def leave_failed_transaction(root, files, monkeypatch):
    fake = FakePackages()
    fake.add("raspi-firmware", files)
    monkeypatch.setitem(transaction.ADAPTERS, "apt", fake)
    package = Package("raspi-firmware", "1.0", "/var/cache/raspi-firmware.deb", sha(b"x"))
    records.create(root, (package,), takes_over=True)


def watch_image(root, boot_dir):
    settings = tamper_settings.under(root, tamper_settings.SETTINGS_FILE)
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(tamper_settings.render(tamper_settings.Settings(boot_dir, "apt")))
    return tamper_settings.under(root, hashes.HASH_FILE)


def tamper_found(root, stored, current):
    state = transaction.State(root, tamper_settings.load(root), stored, current)
    return transaction.check(state, records.every(root)).tamper


def cached_package(root, relative, data):
    path = root / relative.lstrip("/")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return Package("pkg", "1.0", relative, sha(data))


class Commands(dict):
    def __init__(self):
        super().__init__()
        self.seen = []

    def output(self, argv, _stdin):
        self.seen.append(argv)
        answer = self[argv[2] if argv[0] == "chroot" else argv[0]]
        if isinstance(answer, Exception):
            raise answer
        return answer(argv) if callable(answer) else answer


@pytest.fixture
def commands(monkeypatch):
    fake = Commands()
    monkeypatch.setattr(command, "output", fake.output)
    return fake


class FakePackages:
    def __init__(self):
        self.archives = {}
        self.refused = set()
        self.verified = []
        self.failed = False
        self.locked = False

    def interrupted(self, _root):
        return self.failed

    @contextmanager
    def exclusive(self, _root):
        if self.locked:
            raise LimError("A package transaction holds the lock.")
        yield

    def add(self, name, files):
        self.archives[name] = {path: sha(data) for path, data in files.items()}

    def targets(self, _root, lines):
        return tuple(
            Package(name, "1.0", f"/var/cache/{name}.pkg", sha(name.encode()))
            for name in (line.strip() for line in lines)
            if name
        )

    def verifier(self, _root):
        def verify(package):
            self.verified.append(package.name)
            return package.name not in self.refused

        return verify

    def shipped(self, _root, package, _boot_dir):
        return set(self.archives[package.name].items())


class System:
    def __init__(self, root):
        self.root = root
        self.boot = tamper_settings.under(root, BOOT_DIR)
        self.hash_file = tamper_settings.under(root, hashes.HASH_FILE)

    def write_boot(self, relative, data):
        path = self.boot / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def baseline(self):
        hashes.write(self.hash_file, hashes.hash_boot_dir(self.boot))

    def stored(self):
        return hashes.read(self.hash_file)

    def current(self):
        return hashes.hash_boot_dir(self.boot)

    def record_names(self):
        return records.names(self.root)


@pytest.fixture
def fake_packages(monkeypatch):
    fake = FakePackages()
    monkeypatch.setitem(transaction.ADAPTERS, "apt", fake)
    return fake


@pytest.fixture
def system(tmp_path):
    root = tmp_path / "root"
    target = tamper_settings.under(root, tamper_settings.SETTINGS_FILE)
    target.parent.mkdir(parents=True)
    target.write_text(tamper_settings.render(tamper_settings.Settings(BOOT_DIR, "apt")))
    built = System(root)
    built.write_boot("cmdline.txt", b"console=tty1 root=/dev/mapper/root\n")
    built.write_boot("config.txt", b"auto_initramfs=1\n")
    built.write_boot("initramfs8", b"initramfs v1")
    built.write_boot("kernel8.img", b"kernel v1")
    built.write_boot("overlays/disable-bt.dtbo", b"dtbo v1")
    built.baseline()
    return built


@pytest.fixture
def watcher(system, monkeypatch):
    sender = tamper_settings.under(system.root, SENDER)
    sender.parent.mkdir(parents=True, exist_ok=True)
    sender.touch(mode=0o755)
    sent = []

    def output(argv, stdin):
        assert argv[0] == str(sender)
        sent.append((argv[1], json.loads(stdin)))
        return b""

    monkeypatch.setattr(command, "output", output)
    return sent


@pytest.fixture(params=["missing", "unreachable"])
def lost_watcher(request, system, monkeypatch):
    if request.param == "missing":
        return SENDER.name
    sender = tamper_settings.under(system.root, SENDER)
    sender.parent.mkdir(parents=True, exist_ok=True)
    sender.touch(mode=0o755)
    detail = "watcher host unreachable"

    def output(argv, _stdin):
        raise LimError(f"{argv[0]} exited with 1: {detail}")

    monkeypatch.setattr(command, "output", output)
    return detail
