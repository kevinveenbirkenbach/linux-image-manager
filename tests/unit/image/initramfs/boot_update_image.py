import hashlib

from lim.core.device import Device
from lim.image.initramfs import keygen
from lim.image.initramfs.update.options import BootUpdateOptions
from lim.image.session import ImageSession

OLD_KEY = "ssh-ed25519 AAAAold old@host"
NEW_KEY = "ssh-ed25519 AAAAnew new@host"
HOST_KEY = "ecdsa-sha2-nistp256 AAAAE2VjZHNh"


def make_options(**flags):
    values = {
        "check": False,
        "add_tor_unlock": False,
        "authorized_keys": (),
        "replace_authorized_keys": False,
        "rotate_onion": False,
        "rotate_host_keys": False,
    }
    return BootUpdateOptions(**{**values, **flags})


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_image(tmp_path, backend):
    session = ImageSession(Device("sda"))
    session.root_mount_path = tmp_path / "root"
    session.boot_mount_path = tmp_path / "boot"
    root = session.root_mount_path
    for directory in ("etc/initramfs-tools", "boot", "etc/ssh", keygen.ONION_STAGING_DIR):
        (root / directory).mkdir(parents=True)
    session.boot_mount_path.mkdir()
    (session.boot_mount_path / "cmdline.txt").write_text("root=/dev/mapper/x tor_ntp=1.1.1.1\n")
    (session.boot_mount_path / "initramfs8").write_bytes(b"old initramfs")
    (root / "etc/hostname").write_text("pi\n")
    (root / "etc/crypttab").write_text("x UUID=1 none luks,initramfs\n")
    (root / "etc/fstab").write_text("/dev/mapper/x / ext4 defaults 0 1\n")
    (root / keygen.ONION_STAGING_DIR / "hostname").write_text("keep.onion\n")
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
