from tests.e2e.dialog import Step
from tests.e2e.image.stage import ARCH_RPI_VERSION, MANJARO_RELEASE

LUKS_PHRASE = "lim e2e luks passphrase"
HOSTNAME = "lim-e2e"
NEW_PASSPHRASE = ("New passphrase of the disk", "Repeat the passphrase of the disk")


def _boot_choice(device: str, distribution: list[str], encrypted: str) -> list[Step]:
    return [
        Step("its device name", device.removeprefix("/dev/")),
        Step("Type the device name", device.removeprefix("/dev/")),
        Step("Which operating system", "linux"),
        *(Step("Pick a n", choice) for choice in distribution),
        Step("Should the system be encrypted", encrypted),
    ]


def _disk(*, encrypt: bool) -> list[Step]:
    new_system = [
        Step("File system for the new system", "ext4"),
        *(Step(marker, LUKS_PHRASE) for marker in NEW_PASSPHRASE),
    ]
    return [
        Step("Should the image be written to", "y"),
        *(new_system if encrypt else []),
        Step("Should the partition table of", "y"),
        Step("overwritten with zeros", "N"),
    ]


def arch_image(device: str, public_key: str) -> list[Step]:
    return [
        *_boot_choice(device, ["arch", ARCH_RPI_VERSION], "y"),
        Step("remotely unlockable via a Tor onion service", "n"),
        *_disk(encrypt=True),
        Step("SSH public key", public_key),
        Step("renamed to administrator", "n"),
        Step("have sudo rights", "y"),
        Step("New password for root", ""),
        Step("Hostname for the system", HOSTNAME),
        Step("Should the system on the disk be updated", "n"),
    ]


def disk_image(device: str) -> list[Step]:
    return [
        *_boot_choice(device, ["manjaro", MANJARO_RELEASE], "n"),
        *_disk(encrypt=False),
    ]


def encrypted_disk_image(device: str) -> list[Step]:
    return _boot_choice(device, ["manjaro", MANJARO_RELEASE], "y")


def guided_arch(device: str, public_key: str) -> list[Step]:
    name = device.removeprefix("/dev/")
    return [
        Step("Continue?", "y"),
        Step("Pick a n", "arch"),
        Step("Pick a n", ARCH_RPI_VERSION),
        Step("its device name", name),
        Step("Type the device name", name),
        Step("Hostname for the system", HOSTNAME),
        Step("Login name", "pi"),
        Step("Password of the login user", LUKS_PHRASE),
        Step("Repeat the password of the login user", LUKS_PHRASE),
        Step("SSH public key", public_key),
        *(Step(marker, LUKS_PHRASE) for marker in NEW_PASSPHRASE),
    ]
