import contextlib
import json
import os
import shutil
import subprocess
from collections import defaultdict

from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.update import running
from lim.image.initramfs.update.options import BootUpdateMode
from lim.image.security import hostkeys, unlock
from tests.unit.image.initramfs.boot_update_image import KEPT_ONION, build_image

SYSTEM_KEY = "ssh-ed25519 AAAAsystem root@pi"
NEW_SYSTEM_KEY = "ssh-ed25519 AAAAsystemnew root@pi"
INITRAMFS_KEY = "ecdsa-sha2-nistp256 AAAAinitramfs"
TEMP_DIR = "/run/user/1000/tmp.lim0001"
FULL_LISTING = (
    "usr/sbin/dropbear\nroot-Ab12/.ssh/authorized_keys\nusr/bin/tor\n"
    "etc/tor/onion/hs_ed25519_secret_key\n"
)


def remote_mode(name, address, user):
    return BootUpdateMode(remote=name, address=address, remote_user=user, running_system=False)


def saved_record(home, name, record):
    unlock.save_record(home, os.getuid(), os.getgid(), name, record)


def pin_system(home, name):
    known_hosts = hostkeys.known_hosts_path(home)
    known_hosts.parent.mkdir(parents=True, exist_ok=True)
    known_hosts.write_text(f"{hostkeys.system_host_key_alias(name)} {SYSTEM_KEY}\n")


def pinned_record(home):
    saved_record(home, "pi", {"target": KEPT_ONION, "key": "/k", "luks_uuid": "disk-a"})
    pin_system(home, "pi")


def remote_command(argv):
    return argv[argv.index("--") + 2 :]


def running_root(tmp_path):
    backend = InitramfsToolsBackend()
    session = build_image(tmp_path, backend)
    root = session.root_mount_path
    firmware = root / "boot/firmware"
    shutil.move(session.boot_mount_path, firmware)
    (firmware / "config.txt").write_text("auto_initramfs=1\n")
    (root / "boot/initrd.img-6.6-v8").write_bytes(b"old initrd")
    (root / "etc/ssh/ssh_host_ed25519_key.pub").write_text(f"{SYSTEM_KEY}\n")
    key_dir = root / "etc/dropbear/initramfs"
    (key_dir / "dropbear_ed25519_host_key").write_bytes(b"dropbear host key")
    return backend, root


def rebuilds_images(monkeypatch):
    original = InitramfsToolsBackend.rebuild_initramfs

    def rebuild(self, root):
        original(self, root)
        for image in self.initramfs_images(root, running.boot_dir(root)):
            fresh = image.with_name(f"{image.name}.new")
            fresh.write_bytes(b"new initramfs")
            fresh.replace(image)

    monkeypatch.setattr(InitramfsToolsBackend, "rebuild_initramfs", rebuild)


def effective_ssh_config(argv):
    options = argv[argv.index("ssh") + 1 :]
    printed = subprocess.run(
        ["ssh", "-G", "-F", "/dev/null", *options], capture_output=True, text=True, check=True
    ).stdout
    return dict(line.split(" ", 1) for line in printed.splitlines())


class TrustLockHolds:
    def __init__(self, monkeypatch):
        self.depth, self.holds, self.seen = 0, 0, {}
        lock, save, pin = hostkeys.trust_lock, unlock.save_record, hostkeys.pin_known_hosts

        @contextlib.contextmanager
        def counted(owner):
            self.holds += self.depth == 0
            self.depth += 1
            try:
                with lock(owner):
                    yield
            finally:
                self.depth -= 1

        def saving(*args):
            self._mark("record")
            save(*args)

        def pinning(owner, alias, public_keys):
            self._mark(alias)
            pin(owner, alias, public_keys)

        monkeypatch.setattr(hostkeys, "trust_lock", counted)
        monkeypatch.setattr(unlock, "save_record", saving)
        monkeypatch.setattr(hostkeys, "pin_known_hosts", pinning)

    def _mark(self, written):
        self.seen[written] = self.holds if self.depth else None


def result_json(onion):
    return json.dumps(
        {
            "onion": onion,
            "unlock_command": "cryptroot-unlock",
            "host_keys": [INITRAMFS_KEY],
            "system_host_keys": [NEW_SYSTEM_KEY],
        }
    )


class FakeSsh:
    def __init__(self):
        self.captured: list[list[str]] = []
        self.streamed: list[list[str]] = []
        self.codes: defaultdict[str, int] = defaultdict(int)
        self.uploads: list[bytes] = []
        self.run_result = (0, f"[INFO]: log\r\n{result_json(KEPT_ONION)}\r\n")
        self.reboot_code = 0

    def capture(self, argv, data):
        self.captured.append(argv)
        command = remote_command(argv)
        if command[0] == "tar":
            self.uploads.append(data)
        stdout = f"{TEMP_DIR}\n".encode() if command[0] == "mktemp" else b""
        code = self.codes[command[0]]
        return subprocess.CompletedProcess(argv, code, stdout=stdout, stderr=b"")

    def stream(self, argv):
        self.streamed.append(argv)
        if remote_command(argv)[:2] == ["sudo", "reboot"]:
            return self.reboot_code, ""
        return self.run_result

    def commands(self):
        return [remote_command(argv) for argv in [*self.captured, *self.streamed]]
