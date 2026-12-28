import re
from pathlib import Path

from lim.image.initramfs import keygen
from lim.image.initramfs.update import files
from lim.image.initramfs.update import run as boot_update
from lim.image.security.tang.options import NO_TANG
from tests.unit.image.initramfs._boot_update_image import make_options

FSTAB = "etc/fstab"
CONF = "etc/initramfs-tools/initramfs.conf"
ROOT_LINE = "/dev/mapper/x / ext4 defaults 0 1\n"
OPEN_FSTAB = f"{ROOT_LINE}UUID=B00T  /boot/firmware  vfat  defaults  0  2\n"
CLOSED_FSTAB = f"{ROOT_LINE}UUID=B00T  /boot/firmware  vfat  defaults,fmask=0177,dmask=0077  0  2\n"
OPEN_CONF = "MODULES=most\nBUSYBOX=auto"
CLOSED_CONF = "MODULES=most\nBUSYBOX=auto\nUMASK=0077\n"
HOST_KEY = "etc/dropbear/initramfs/dropbear_ed25519_host_key"
ONION_KEY = f"{keygen.ONION_STAGING_DIR}/hs_ed25519_secret_key"
ADVICE = "every account on this system could read"


def leave_open(root):
    (root / FSTAB).write_text(OPEN_FSTAB)
    (root / CONF).write_text(OPEN_CONF)
    (root / HOST_KEY).write_bytes(b"old host key")
    (root / ONION_KEY).write_bytes(b"old onion key")
    image = root / "boot/initrd.img-6.6-v8"
    image.write_bytes(b"old initrd")
    image.chmod(0o644)
    return image


def texts(root):
    return (root / FSTAB).read_text(), (root / CONF).read_text()


def mode(path):
    return path.stat().st_mode & 0o777


def report(backend, session):
    boot_mount = Path(session.boot_bind_target())
    return files.report(backend, session.root_mount_path, boot_mount, make_options())


def update(backend, session):
    boot_update.update_image(make_options(), session, backend, NO_TANG)


def advised(capsys):
    said = " ".join(capsys.readouterr().out.split())
    return re.findall(r"--rotate-[a-z-]+", said.partition(ADVICE)[2])
