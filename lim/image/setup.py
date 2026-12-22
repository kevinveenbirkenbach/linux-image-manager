from lim.core import device as device_module
from lim.core import system, ui, write_plan
from lim.core.errors import LimError
from lim.image.acquire import cache, choosers, transfer, verify
from lim.image.initramfs import can_encrypt
from lim.image.plan import ImagePlan
from lim.image.raspberry import ask_public_key, configure_raspberry_image
from lim.image.security.tang.options import TangOptions
from lim.image.session import ImageSession


def _configures_image(plan: ImagePlan) -> bool:
    return bool(plan.raspberry_pi_version)


def _refuse_unconfigurable_encryption(plan: ImagePlan) -> None:
    if not plan.encrypt_system or _configures_image(plan):
        return
    message = f"lim --type image cannot encrypt {plan.distribution}."
    if can_encrypt(plan):
        message += " Use lim --type guided, which can."
    raise LimError(message)


def _refuse_plain_root_for_encryption(plan: ImagePlan, session: ImageSession) -> None:
    if plan.encrypt_system and not session.root_is_luks():
        raise LimError(
            f"Encryption was requested but the root on {session.device.path} is not LUKS: "
            "transfer the image to encrypt it."
        )


def _choose_and_verify_image(plan: ImagePlan) -> None:
    plan.operation_system = ui.ask(
        "Which operation system would you like to use [linux,windows,...]?"
    )
    if plan.operation_system == "linux":
        choosers.choose_linux_image(plan)
        plan.encrypt_system = ui.confirm("Should the system be encrypted?")
        if plan.encrypt_system:
            plan.tor_unlock = ui.confirm(
                "Should the system be remotely unlockable via a Tor onion service?"
            )
        _refuse_unconfigurable_encryption(plan)
        ui.info("Generating os-image...")
        transfer.download_image(plan, force_prompt=True)
    else:
        choosers.choose_local_image(plan)

    verify.confirm_unverified(plan)
    verify.verify_image(plan)


def _refuse_tang_without_encryption(plan: ImagePlan, tang: TangOptions) -> None:
    if tang.binds() and not (plan.encrypt_system and _configures_image(plan)):
        raise LimError(
            "The --tang-* binding options need an encrypted image whose boot lim configures."
        )


def run_setup(tang: TangOptions) -> None:
    ui.info("Setupscript for images started...")
    ui.info("Checking if root...")
    if not system.is_root():
        raise LimError("This script must be executed as root!")

    plan = ImagePlan()
    cache.prepare_image_folder(plan)
    device = write_plan.confirm_plan(
        device_module.select_unmounted_device(), write_plan.ERASES_DEVICE
    )
    _choose_and_verify_image(plan)
    _refuse_tang_without_encryption(plan, tang)
    public_key_path = (
        ask_public_key(required=plan.encrypt_system) if _configures_image(plan) else ""
    )

    session = ImageSession(device)
    try:
        session.make_working_folder()
        session.make_mount_folders()

        plan.root_filesystem = ui.ask("Which filesystem should be used? E.g.:btrfs,ext4... (none):")

        if ui.confirm(f"Should the image be transfered to {device.path}?"):
            transfer.transfer_image(plan, session)
        else:
            ui.info("Skipping image transfer...")
            device_module.refuse_changed(device)
            _refuse_plain_root_for_encryption(plan, session)

        if _configures_image(plan):
            configure_raspberry_image(plan, session, public_key_path, tang)
    finally:
        session.destructor()

    ui.success("Setup successfull :)")
