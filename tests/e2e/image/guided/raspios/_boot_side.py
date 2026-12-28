import base64
import ctypes
import json
from dataclasses import dataclass
from pathlib import Path

from lim import config
from lim.image.security import hostkeys, unlock
from tests.e2e.image import _answers
from tests.e2e.image.guided._initramfs import is_private_part_of
from tests.e2e.image.guided._opened_disk import Disk
from tests.e2e.image.guided.raspios import _tree as tree
from tests.e2e.image.source import _raspios as raspios

PROGRAMS = (
    "usr/sbin/cryptsetup",
    "usr/sbin/dropbear",
    "usr/bin/cryptroot-unlock",
    "usr/bin/tor",
    "usr/local/bin/busybox",
    "scripts/init-premount/tor",
    "scripts/init-bottom/tor",
)
NAME_SERVICE = "usr/lib/aarch64-linux-gnu/libnss_dns.so.2"
LONGEST_BUILD = 120
DROPBEAR_KEYS = tuple(f"dropbear_{kind}_host_key" for kind in ("ecdsa", "ed25519", "rsa"))


@dataclass(frozen=True)
class Trust:
    record: dict
    pins: dict[str, set[str]]


def trust_of(home: Path) -> Trust:
    record = json.loads((unlock.records_dir(home) / f"{_answers.HOSTNAME}.json").read_text())
    pins: dict[str, set[str]] = {}
    for line in hostkeys.known_hosts_path(home).read_text().splitlines():
        alias, key = line.split(" ", 1)
        pins.setdefault(alias, set()).add(key)
    return Trust(record, pins)


def assert_saved_files_belong_to(operator: str, home: Path) -> None:
    saved = [home / hostkeys.SSH_CONFIG_SUBPATH, *(home / ".config").rglob("*")]
    assert {path.owner() for path in saved} == {operator}


def public_part(line: str) -> str:
    return " ".join(line.split()[:2])


def assert_found_by_new_uuids(finished: Disk) -> None:
    mapper_name = f"linux-image-manager-{finished.luks_uuid}"
    assert sorted(fields[:2] for fields in finished.table("fstab")) == [
        [f"/dev/mapper/{mapper_name}", "/"],
        [f"UUID={finished.boot_uuid}", "/boot/firmware"],
        ["proc", "/proc"],
    ]
    assert finished.table("crypttab") == [
        [mapper_name, f"UUID={finished.luks_uuid}", "none", "luks,initramfs"]
    ]
    arguments = finished.kernel_arguments()
    assert [word for word in arguments if word.startswith("root=")] == [
        f"root=/dev/mapper/{mapper_name}"
    ]
    assert f"ip=::::{_answers.HOSTNAME}:eth0:dhcp" in arguments
    assert "net.ifnames=0" in arguments
    assert any(word.startswith("tor_ntp=") for word in arguments)


def account(finished: Disk, table: str, name: str) -> list[str]:
    lines = (finished.root / "etc" / table).read_text().splitlines()
    [found] = [line for line in lines if line.startswith(f"{name}:")]
    return found.split(":")


def hashed(phrase: str, setting: str) -> str:
    libcrypt = ctypes.CDLL("libcrypt.so.1")
    libcrypt.crypt.restype = ctypes.c_char_p
    return libcrypt.crypt(phrase.encode(), setting.encode()).decode()


def assert_has_password(finished: Disk, user: str, phrase: str) -> None:
    stored = account(finished, "shadow", user)[1]
    assert hashed(phrase, stored) == stored


def assert_ssh_takes_only_keys(finished: Disk) -> None:
    settings = (finished.root / "etc/ssh/sshd_config").read_text().splitlines()
    first = next(line for line in settings if line.startswith("PasswordAuthentication"))
    assert first == "PasswordAuthentication no"


def initramfs_of(finished: Disk, kernel: str) -> Path:
    return finished.root / f"boot/initrd.img-{kernel}"


def unpacked(finished: Disk, kernel: str, workdir: Path) -> Path:
    return tree.unpacked(initramfs_of(finished, kernel), workdir / f"initramfs-{kernel}")


def authorized_keys(initramfs: Path) -> str:
    [path] = initramfs.glob("root-*/.ssh/authorized_keys")
    return path.read_text()


def assert_opens_the_disk(initramfs: Path, kernel: str, finished: Disk) -> None:
    unusable = [name for name in PROGRAMS if not (initramfs / name).stat().st_mode & 0o111]
    assert unusable == []
    assert (initramfs / NAME_SERVICE).is_file()
    built = initramfs_of(finished, kernel).stat().st_mtime
    assert 0 <= built - int((initramfs / tree.BUILD_TIME).read_text()) <= LONGEST_BUILD
    mapper_name = f"linux-image-manager-{finished.luks_uuid}"
    [root] = (initramfs / "cryptroot/crypttab").read_text().splitlines()
    assert root.split() == [mapper_name, f"UUID={finished.luks_uuid}", "none", "luks,initramfs"]
    module = initramfs / "usr/lib/modules" / kernel / raspios.DM_CRYPT
    assert module.read_text() == f"dm-crypt of {kernel}\n"


def assert_started_by_the_firmware(finished: Disk, kernel: str) -> None:
    image, initramfs = raspios.KERNELS[kernel]
    built = initramfs_of(finished, kernel).read_bytes()
    assert (finished.boot / initramfs).read_bytes() == built
    assert (finished.boot / image).read_text() == f"kernel {kernel}\n"


def assert_reached_at(initramfs: Path, address: str) -> None:
    onion = initramfs / "etc/tor/onion"
    assert (onion / "hostname").read_text().strip() == address
    assert address.removesuffix(".onion") in (onion / "hs_ed25519_secret_key").read_text()
    assert onion.stat().st_mode & 0o777 == 0o700
    assert (onion / "hs_ed25519_secret_key").stat().st_mode & 0o777 == 0o600
    torrc = config.CONFIGURATION_PATH / "initramfs-tools/torrc"
    assert (initramfs / "etc/tor/torrc").read_bytes() == torrc.read_bytes()


def assert_answers_as(initramfs: Path, trust: Trust) -> None:
    assert_reached_at(initramfs, trust.record["target"])
    keys = [(initramfs / "etc/dropbear" / name).read_bytes() for name in DROPBEAR_KEYS]
    pinned = trust.pins[hostkeys.host_key_alias(_answers.HOSTNAME)]
    public_keys = [base64.b64decode(pin.split()[1]) for pin in pinned]
    assert all(any(is_private_part_of(public, key) for key in keys) for public in public_keys)
    assert len(pinned) == len(DROPBEAR_KEYS)
