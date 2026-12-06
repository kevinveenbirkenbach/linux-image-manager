from tests.e2e.dialog import Step
from tests.e2e.image.stage import ARCH_RPI_VERSION, MANJARO_RELEASE

LUKS_PHRASE = "lim e2e luks passphrase"
HOSTNAME = "lim-e2e"


def image_choice(device: str, distribution: list[str]) -> list[Step]:
    return [
        Step("name of the device", device.removeprefix("/dev/")),
        Step("Which operation system", "linux"),
        *(Step("Pick a number or name", choice) for choice in distribution),
        Step("Should the system be encrypted", "y"),
        Step("remotely unlockable via a Tor onion service", "n"),
        Step("Should the image download be forced", "n"),
    ]


def image_transfer() -> list[Step]:
    return [
        Step("Which filesystem should be used", "ext4"),
        Step("Should the image be transfered", "y"),
        Step("Should the partition table of", "y"),
        Step("overwritten with zeros", "N"),
        Step("luksFormat", LUKS_PHRASE),
        Step("luksOpen", LUKS_PHRASE),
    ]


def arch_image(device: str, public_key: str) -> list[Step]:
    return [
        *image_choice(device, ["arch", ARCH_RPI_VERSION]),
        Step("Enter the path to the SSH key", public_key),
        *image_transfer(),
        Step("renamed to administrator", "n"),
        Step("have sudo rights", "y"),
        Step("Type in new password", ""),
        Step("Type in the hostname", HOSTNAME),
        Step("Should the system be updated", "n"),
    ]


def disk_image(device: str) -> list[Step]:
    return [
        *image_choice(device, ["manjaro", "gnome", MANJARO_RELEASE]),
        *image_transfer(),
    ]


def guided_arch(device: str, public_key: str) -> list[Step]:
    name = device.removeprefix("/dev/")
    return [
        Step("Continue?", "y"),
        Step("Pick a number or name", "arch"),
        Step("Pick a number or name", ARCH_RPI_VERSION),
        Step("name of the device", name),
        Step("Retype the device name", name),
        Step("Hostname for the system", HOSTNAME),
        Step("Login username", "pi"),
        Step("Password for pi", LUKS_PHRASE),
        Step("Repeat the password for pi", LUKS_PHRASE),
        Step("Path to the SSH PUBLIC key", public_key),
    ]
