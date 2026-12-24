from tests.e2e.dialog import Step
from tests.e2e.image.stage import ARCH_RPI_VERSION, MANJARO_RELEASE

LUKS_PHRASE = "lim e2e luks passphrase"
HOSTNAME = "lim-e2e"


def distribution_choice(device: str, distribution: list[str], *, encrypt: bool) -> list[Step]:
    encryption = (
        [
            Step("Should the system be encrypted", "y"),
            Step("remotely unlockable via a Tor onion service", "n"),
        ]
        if encrypt
        else [Step("Should the system be encrypted", "n")]
    )
    return [
        Step("name of the device", device.removeprefix("/dev/")),
        Step("Type the device name", device.removeprefix("/dev/")),
        Step("Which operation system", "linux"),
        *(Step("Pick a number or name", choice) for choice in distribution),
        *encryption,
    ]


def image_choice(device: str, distribution: list[str], *, encrypt: bool) -> list[Step]:
    return [
        *distribution_choice(device, distribution, encrypt=encrypt),
        Step("Should the image download be forced", "n"),
    ]


def image_transfer(*, encrypt: bool) -> list[Step]:
    luks = [Step("luksFormat", LUKS_PHRASE), Step("luksOpen", LUKS_PHRASE)] if encrypt else []
    return [
        Step("Which filesystem should be used", "ext4"),
        Step("Should the image be transfered", "y"),
        Step("Should the partition table of", "y"),
        Step("overwritten with zeros", "N"),
        *luks,
    ]


def arch_image(device: str, public_key: str) -> list[Step]:
    return [
        *image_choice(device, ["arch", ARCH_RPI_VERSION], encrypt=True),
        Step("Enter the path to the SSH key", public_key),
        *image_transfer(encrypt=True),
        Step("renamed to administrator", "n"),
        Step("have sudo rights", "y"),
        Step("Type in new password", ""),
        Step("Type in the hostname", HOSTNAME),
        Step("Should the system be updated", "n"),
    ]


def disk_image(device: str) -> list[Step]:
    return [
        *image_choice(device, ["manjaro", "gnome", MANJARO_RELEASE], encrypt=False),
        *image_transfer(encrypt=False),
    ]


def guided_arch(device: str, public_key: str) -> list[Step]:
    name = device.removeprefix("/dev/")
    return [
        Step("Continue?", "y"),
        Step("Pick a number or name", "arch"),
        Step("Pick a number or name", ARCH_RPI_VERSION),
        Step("name of the device", name),
        Step("Type the device name", name),
        Step("Hostname for the system", HOSTNAME),
        Step("Login username", "pi"),
        Step("Password for pi", LUKS_PHRASE),
        Step("Repeat the password for pi", LUKS_PHRASE),
        Step("Path to the SSH PUBLIC key", public_key),
    ]


def guided_arch_build(device: str, public_key: str) -> list[Step]:
    return [
        *guided_arch(device, public_key),
        Step("luksFormat", LUKS_PHRASE),
        Step("luksOpen", LUKS_PHRASE),
    ]
