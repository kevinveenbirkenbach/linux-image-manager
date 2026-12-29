from tests.e2e._dialog import Step
from tests.e2e.image._stage import (
    ARCH_RPI_VERSION,
    MANJARO_RELEASE,
    RASPIOS_VARIANT,
    RETROPIE_VERSION,
)

LUKS_PHRASE = "lim e2e luks passphrase"
HOSTNAME = "lim-e2e"
LOGIN_USER = "keeper"
LOGIN_PHRASE = "lim e2e login password"
NEW_PASSPHRASE = ("New passphrase of the disk", "Repeat the passphrase of the disk")
INSIDE = "You are inside the image now"


def _boot_choice(device: str, distribution: list[str], encrypted: str) -> list[Step]:
    return [
        Step("its device name", device.removeprefix("/dev/")),
        Step("Type the device name", device.removeprefix("/dev/")),
        Step("Which operating system", "linux"),
        *(Step("Pick a n", choice) for choice in distribution),
        Step("Should the system be encrypted", encrypted),
    ]


def _disk(*, encrypt: bool, zeros: str) -> list[Step]:
    new_system = [
        Step("File system for the new system", "ext4"),
        *(Step(marker, LUKS_PHRASE) for marker in NEW_PASSPHRASE),
    ]
    return [
        Step("Should the image be written to", "y"),
        *(new_system if encrypt else []),
        Step("Should the partition table of", "y"),
        Step("overwritten with zeros", zeros),
    ]


def arch_image(device: str, public_key: str, tor: str) -> list[Step]:
    return [
        *_boot_choice(device, ["arch", ARCH_RPI_VERSION], "y"),
        Step("remotely unlockable via a Tor onion service", tor),
        *_disk(encrypt=True, zeros="N"),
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
        *_disk(encrypt=False, zeros="N"),
    ]


def encrypted_disk_image(device: str) -> list[Step]:
    return _boot_choice(device, ["manjaro", MANJARO_RELEASE], "y")


def raspios_image(device: str, zeros: str) -> list[Step]:
    return [
        *_boot_choice(device, ["raspios", RASPIOS_VARIANT], "n"),
        *_disk(encrypt=False, zeros=zeros),
    ]


def encrypted_raspios_image(device: str) -> list[Step]:
    return _boot_choice(device, ["raspios", RASPIOS_VARIANT], "y")


def encrypted_retropie_image(device: str) -> list[Step]:
    return _boot_choice(device, ["retropie", RETROPIE_VERSION], "y")


def retropie_image(device: str, public_key: str) -> list[Step]:
    written, *erased = _disk(encrypt=False, zeros="N")
    return [
        *_boot_choice(device, ["retropie", RETROPIE_VERSION], "n"),
        Step("Should it be downloaded again", "n"),
        written,
        Step("File system the image uses", ""),
        *erased,
        Step("SSH public key", public_key),
        Step("renamed to administrator", "y"),
        Step("have sudo rights", "y"),
        Step("New password for root", LOGIN_PHRASE),
        Step("Repeat the new password", LOGIN_PHRASE),
        Step("Hostname for the system", HOSTNAME),
        Step("Should the system on the disk be updated", "y"),
        Step("RetroFlag GPi Case", "n"),
    ]


def _guided(
    device: str, public_key: str, distribution: list[str], login: tuple[str, str]
) -> list[Step]:
    name = device.removeprefix("/dev/")
    user, password = login
    return [
        Step("Continue?", "y"),
        *(Step("Pick a n", choice) for choice in distribution),
        Step("its device name", name),
        Step("Type the device name", name),
        Step("Hostname for the system", HOSTNAME),
        Step("Login name", user),
        Step("Password of the login user", password),
        Step("Repeat the password of the login user", password),
        Step("SSH public key", public_key),
        *(Step(marker, LUKS_PHRASE) for marker in NEW_PASSPHRASE),
    ]


def guided_arch(device: str, public_key: str) -> list[Step]:
    return _guided(device, public_key, ["arch", ARCH_RPI_VERSION], ("pi", LUKS_PHRASE))


def guided_pi4(device: str, public_key: str) -> list[Step]:
    return _guided(device, public_key, [], (LOGIN_USER, LOGIN_PHRASE))


def boot_update(device: str, flags: list[str]) -> list[Step]:
    name = device.removeprefix("/dev/")
    typed = [] if "--check" in flags else [Step("Type the device name", name)]
    return [Step("its device name", name), *typed, Step("luksOpen", LUKS_PHRASE)]


def chroot(device: str, command: str) -> list[Step]:
    name = device.removeprefix("/dev/")
    return [
        Step("its device name", name),
        Step("luksOpen", LUKS_PHRASE),
        Step(INSIDE, command),
    ]
