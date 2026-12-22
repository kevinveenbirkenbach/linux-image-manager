from lim import catalog
from lim.core import runner, ui
from lim.core.errors import LimError
from lim.core.profiles import ImageSource
from lim.image.plan import ImagePlan

ARCH_DOWNLOAD_URL = "http://os.archlinuxarm.org/os/"


def _choose(prompt: str, options: list[str]) -> str:
    ui.info(f"{prompt}:")
    for index, name in enumerate(options, 1):
        ui.info(f"  {index}) {name}")
    answer = ui.ask("Pick a number or name:").strip()
    if answer in options:
        return answer
    if answer.isdigit() and 1 <= int(answer) <= len(options):
        return options[int(answer) - 1]
    return answer


def choose_arch(plan: ImagePlan) -> None:
    apply_arch(plan, _choose("Which Raspberry Pi version", list(catalog.arch_rpi_images())))


def apply_arch(plan: ImagePlan, version: str) -> None:
    entry = catalog.arch_rpi_images().get(version)
    if entry is None:
        raise LimError(f"Version {version} isn't supported.")
    plan.raspberry_pi_version = version
    plan.architecture = entry["architecture"]
    plan.boot_size = "+500M"
    plan.base_download_url = catalog.override("arch_download_url", ARCH_DOWNLOAD_URL)
    plan.image_name = entry["image"]
    plan.luks_memory_cost = entry["luks_memory_cost"]
    plan.signing_key_fingerprint = entry["signing_key_fingerprint"]
    plan.signature_not_before = entry["signature_not_before"]


def choose_manjaro(plan: ImagePlan) -> None:
    plan.boot_size = "+500M"
    flavour = _choose("Which Manjaro version", ["architect", "gnome"])
    if flavour == "architect":
        plan.image_checksum = "6b1c2fce12f244c1e32212767a9d3af2cf8263b2"
        plan.base_download_url = (
            "https://osdn.net/frs/redir.php?m=dotsrc&f=%2Fstorage%2Fg%2Fm%2Fma"
            "%2Fmanjaro%2Farchitect%2F20.0%2F"
        )
        plan.image_name = "manjaro-architect-20.0-200426-linux56.iso"
    elif flavour == "gnome":
        apply_manjaro_gnome(
            plan, _choose("Which Gnome release", list(catalog.manjaro_gnome_releases()))
        )
    else:
        raise LimError(f"Manjaro version {flavour} isn't supported.")


def apply_manjaro_gnome(plan: ImagePlan, release: str) -> None:
    entry = catalog.manjaro_gnome_releases().get(release)
    if entry is None:
        raise LimError(f"Gnome release {release} isn't supported.")
    plan.boot_size = "+500M"
    plan.image_checksum = entry.get("checksum")
    plan.base_download_url = entry["url"]
    plan.image_name = entry["image"]
    plan.luks_memory_cost = entry.get("luks_memory_cost")
    plan.raspberry_pi_version = entry.get("raspberry_pi_version")
    plan.architecture = entry.get("architecture")


def choose_moode(plan: ImagePlan) -> None:
    if not ui.confirm(
        "moOde ships only a 64-bit image: it boots on Raspberry Pi 3, 4, 400, 5 and "
        "Zero 2 W, not on Pi 1, Pi 2 or Zero (W). Is the target one of those models?"
    ):
        raise LimError("moOde needs a 64-bit Raspberry Pi: 3, 4, 400, 5 or Zero 2 W.")
    plan.architecture = "aarch64"
    plan.boot_size = "+200M"
    entry = catalog.release_image("moode", "lite")
    plan.image_checksum = entry["checksum"]
    plan.base_download_url = entry["url"]
    plan.image_name = entry["image"]


def choose_retropie(plan: ImagePlan) -> None:
    plan.boot_size = "+500M"
    version = _choose("Which RetroPie version", list(catalog.retropie_images()))
    entry = catalog.retropie_images().get(version)
    if entry is None:
        raise LimError(f"Version {version} isn't supported.")
    plan.raspberry_pi_version = version
    plan.architecture = entry["architecture"]
    plan.base_download_url = entry["url"]
    plan.image_checksum = entry["checksum"]
    plan.image_name = entry["image"]


def choose_raspios(plan: ImagePlan) -> None:
    apply_raspios(plan, _choose("Which Raspberry Pi OS image", list(catalog.raspios_images())))


def apply_raspios(plan: ImagePlan, variant: str) -> None:
    entry = catalog.raspios_images().get(variant)
    if entry is None:
        raise LimError(f"Raspberry Pi OS variant {variant} isn't supported.")
    plan.boot_size = "+512M"
    plan.root_filesystem = "ext4"
    plan.architecture = entry["architecture"]
    plan.source_url = entry["source_url"]
    plan.image_name = entry["image"]
    plan.luks_memory_cost = entry.get("luks_memory_cost")
    plan.image_checksum = entry["sha256"]


def choose_torbox(plan: ImagePlan) -> None:
    plan.base_download_url = "https://www.torbox.ch/data/"
    plan.image_name = "torbox-20220102-v050.gz"
    plan.image_checksum = "0E1BA7FFD14AAAE5F0462C8293D95B62C3BF1D9E726E26977BD04772C55680D3"
    plan.boot_size = "+200M"


def choose_android_x86(plan: ImagePlan) -> None:
    plan.base_download_url = (
        "https://www.fosshub.com/Android-x86.html?dwl=android-x86_64-9.0-r2.iso"
    )
    plan.image_name = "android-x86_64-9.0-r2.iso"
    plan.image_checksum = "f7eb8fc56f29ad5432335dc054183acf086c539f3990f0b6e9ff58bd6df4604e"
    plan.boot_size = "+500M"


DISTRIBUTION_CHOOSERS = {
    "android-x86": choose_android_x86,
    "torbox": choose_torbox,
    "arch": choose_arch,
    "manjaro": choose_manjaro,
    "moode": choose_moode,
    "retropie": choose_retropie,
    "raspios": choose_raspios,
}


CATALOG_APPLIERS = {
    "arch_rpi_images": apply_arch,
    "raspios_images": apply_raspios,
    "manjaro_gnome_releases": apply_manjaro_gnome,
}


def preselect(plan: ImagePlan, source: ImageSource) -> None:
    ui.info(f"Profile image: {source.distribution}, {source.table} {source.key}.")
    plan.distribution = source.distribution
    CATALOG_APPLIERS[source.table](plan, source.key)


def choose_linux_image(plan: ImagePlan) -> None:
    distribution = _choose("Which distribution", list(DISTRIBUTION_CHOOSERS))
    chooser = DISTRIBUTION_CHOOSERS.get(distribution)
    if chooser is None:
        raise LimError(f"Distribution {distribution} isn't supported.")
    plan.distribution = distribution
    chooser(plan)


def choose_local_image(plan: ImagePlan) -> None:
    ui.info("Available images:")
    runner.run(["ls", "-l", str(plan.image_folder)], check=False)
    plan.image_name = ui.ask("Which image would you like to use?")
