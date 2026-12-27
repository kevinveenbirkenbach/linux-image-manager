from lim import catalog
from lim.core import fsutil, system, ui
from lim.core.errors import LimError
from lim.core.profiles import ImageSource
from lim.image.plan import ImagePlan

ARCH_DOWNLOAD_URL = "http://os.archlinuxarm.org/os/"


def _numbered(options: list[str]) -> dict[str, str]:
    numbered = {str(index): name for index, name in enumerate(options, 1)}
    misleading = any(name in numbered and numbered[name] != name for name in options)
    return {} if misleading else numbered


def _choose(prompt: str, options: list[str]) -> str:
    ui.info(f"{prompt}?")
    numbered = _numbered(options)
    ask_for = "Pick a number or name:" if numbered else "Pick a name:"
    for index, name in enumerate(options, 1):
        ui.say(f"  {index}) {name}" if numbered else f"  {name}")
    while True:
        answer = ui.ask(ask_for)
        chosen = answer if answer in options else numbered.get(answer)
        if chosen:
            ui.info(f"Selected: {chosen}")
            return chosen
        ui.ask_again(f"{answer!r} is not in the list." if answer else "Type one entry of the list.")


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
    apply_manjaro_gnome(
        plan, _choose("Which release of Manjaro Gnome", list(catalog.manjaro_gnome_releases()))
    )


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
    ui.info("moOde does not run on a Raspberry Pi 1, 2, Zero or Zero W.")
    if not ui.confirm("Is yours a Raspberry Pi 3, 4, 400, 5 or Zero 2 W?"):
        raise LimError("moOde needs a 64-bit Raspberry Pi: 3, 4, 400, 5 or Zero 2 W.")
    plan.architecture = "aarch64"
    plan.luks_memory_cost = "128000"
    plan.boot_size = "+200M"
    entry = catalog.release_image("moode", "lite")
    plan.image_checksum = entry["checksum"]
    plan.base_download_url = entry["url"]
    plan.image_name = entry["image"]


def choose_retropie(plan: ImagePlan) -> None:
    plan.boot_size = "+500M"
    version = _choose("Which RetroPie version", list(catalog.retropie_images()))
    entry = catalog.retropie_images()[version]
    plan.raspberry_pi_version = version
    plan.architecture = entry["architecture"]
    plan.luks_memory_cost = entry["luks_memory_cost"]
    plan.base_download_url = entry["url"]
    plan.image_checksum = entry["checksum"]
    plan.image_name = entry["image"]


def choose_raspios(plan: ImagePlan) -> None:
    ui.info(
        "lite has no desktop. An image with 64 needs a Raspberry Pi 3, 4, 400, 5 or Zero 2 W; one "
        "with 32 runs on every model."
    )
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
    plan.base_download_url = "https://github.com/zotil/TorBox/releases/download/v.0.5.5-22.03.2026/"
    plan.image_name = "torbox-20260322-v055.img.xz"
    plan.image_checksum = "4a28964608d54d2541f2078981d9903e5b83dde7fa7a8be5de8e0e33033a1c08"
    plan.boot_size = "+200M"


def choose_android_x86(plan: ImagePlan) -> None:
    plan.base_download_url = "https://downloads.sourceforge.net/project/android-x86/Release%209.0/"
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


@catalog.refuse_gaps()
def preselect(plan: ImagePlan, source: ImageSource) -> None:
    ui.info(f"The profile chooses the image: {source.distribution} {source.key}.")
    plan.distribution = source.distribution
    CATALOG_APPLIERS[source.table](plan, source.key)


@catalog.refuse_gaps()
def choose_linux_image(plan: ImagePlan) -> None:
    plan.distribution = _choose("Which distribution", list(DISTRIBUTION_CHOOSERS))
    DISTRIBUTION_CHOOSERS[plan.distribution](plan)


def choose_local_image(plan: ImagePlan) -> None:
    ui.info(f"Image files in {plan.image_folder}:")
    for entry in sorted(plan.image_folder.iterdir()):
        ui.say(f"  {entry.name if entry.name.isprintable() else ascii(entry.name)}")
    while True:
        typed = ui.ask("Name of the image file:")
        plan.image_name = str(system.user_path(typed)) if typed.startswith("~") else typed
        if fsutil.names_a_file(plan.image_path):
            return
        ui.ask_again(f"There is no file {plan.image_path}. Copy the image there, or type a name.")
