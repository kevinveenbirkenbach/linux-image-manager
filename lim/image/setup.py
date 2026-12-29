from lim.core import device as device_module
from lim.core import system, ui, write_plan
from lim.core.errors import LimError
from lim.image import crossarch
from lim.image.acquire import cache, choosers, questions, tools, transfer, verify
from lim.image.initramfs import can_encrypt
from lim.image.plan import DiskAnswers, ImagePlan, SystemAnswers
from lim.image.raspberry import ask_about_the_system, configure_raspberry_image
from lim.image.security.tang.options import TangOptions
from lim.image.session import ImageSession


def _configures_image(plan: ImagePlan) -> bool:
    return bool(plan.raspberry_pi_version)


def _refuse_unconfigurable_encryption(plan: ImagePlan) -> None:
    if not plan.encrypt_system or (_configures_image(plan) and can_encrypt(plan)):
        return
    message = f"lim --type image cannot encrypt {plan.distribution}."
    if can_encrypt(plan):
        message += " Use lim --type guided, which can."
    raise LimError(message)


def _refuse_plain_root_for_encryption(plan: ImagePlan, session: ImageSession) -> None:
    if plan.encrypt_system and not session.root_is_luks():
        raise LimError(
            f"Encryption was requested but the root on {session.device.path} is not LUKS: "
            "start again and answer y to write the image."
        )


def _ask_operating_system() -> str:
    while True:
        answer = ui.ask("Which operating system? (linux, or another one such as windows)")
        if answer:
            return answer.lower()
        ui.ask_again("Type linux, or the name of the other system.")


def _choose_other(plan: ImagePlan) -> None:
    ui.info(f"For {plan.operation_system}, lim writes an image file that you have already.")
    cache.make_image_folder(plan)
    choosers.choose_local_image(plan)
    transfer.decompress_command(plan.image_path)


def _choose_linux(plan: ImagePlan) -> None:
    choosers.choose_linux_image(plan)
    plan.encrypt_system = ui.confirm("Should the system be encrypted?")
    _refuse_unconfigurable_encryption(plan)
    if plan.encrypt_system:
        plan.tor_unlock = ui.confirm(
            "Should the system be remotely unlockable via a Tor onion service?"
        )
    if not _configures_image(plan):
        ui.warning(
            f"lim does not set up {plan.distribution}. If it comes with a user and a password, "
            "everybody can look them up: change the password at the first start."
        )
    elif plan.architecture:
        crossarch.ensure_ready(plan.architecture)


def _choose_image(plan: ImagePlan) -> None:
    plan.operation_system = _ask_operating_system()
    if plan.operation_system != "linux":
        _choose_other(plan)
    else:
        _choose_linux(plan)
    verify.confirm_unverified(plan)


def _refuse_tang_without_encryption(plan: ImagePlan, tang: TangOptions) -> None:
    if tang.binds() and not (plan.encrypt_system and _configures_image(plan)):
        raise LimError(
            "The --tang-* binding options need an encrypted image whose boot lim configures."
        )


def _tell_what_the_answers_do(plan: ImagePlan, path: str) -> None:
    no = "n leaves the disk as it is."
    if _configures_image(plan):
        no = (
            "n keeps the system that is on it, and lim sets it up as you answer next: user, SSH "
            "key, hostname, packages and boot files."
        )
    elif plan.download_url is not None:
        no = "n leaves the disk as it is, and lim only gets and checks the image."
    ui.info(f"y erases {path} and writes the image. {no}")


def _check_the_old_system(plan: ImagePlan, session: ImageSession) -> None:
    encrypted = _configures_image(plan) and session.root_is_luks()
    tools.require_for_the_old_system(plan, encrypted=encrypted)
    if _configures_image(plan):
        _refuse_plain_root_for_encryption(plan, session)


def _ask_how_to_write(plan: ImagePlan, device: device_module.Device) -> DiskAnswers:
    tools.require_for_the_new_system(plan)
    passphrase = questions.ask_luks_passphrase() if plan.encrypt_system else None
    question = f"Should the partition table of {device.path} be deleted first?"
    if plan.download_url is not None:
        question += " The disk gets a new one in any case."
    return DiskAnswers(
        written=True,
        passphrase=passphrase,
        wipe=ui.confirm(question),
        zeros=device_module.ask_zeros(device),
    )


def _ask_about_the_disk(plan: ImagePlan, session: ImageSession) -> DiskAnswers:
    device = session.device
    _tell_what_the_answers_do(plan, device.path)
    written = ui.confirm(f"Should the image be written to {device.path}?")
    if not written:
        _check_the_old_system(plan, session)
    if _configures_image(plan):
        plan.root_filesystem = questions.ask_file_system(plan, written=written)
    if written:
        return _ask_how_to_write(plan, device)
    return DiskAnswers(written=False, passphrase=None, wipe=False, zeros=0)


def _write_image(plan: ImagePlan, session: ImageSession, answers: DiskAnswers) -> None:
    session.luks_passphrase = answers.passphrase
    if answers.wipe:
        transfer.clear_signatures(session)
    device_module.overwrite_device(session.device, answers.zeros)
    transfer.transfer_image(plan, session)


def _work_on_the_disk(
    plan: ImagePlan,
    session: ImageSession,
    disk: DiskAnswers,
    system_answers: SystemAnswers | None,
    tang: TangOptions,
) -> None:
    try:
        session.make_working_folder()
        session.make_mount_folders()
        if disk.written:
            _write_image(plan, session, disk)
        elif system_answers is not None:
            _refuse_plain_root_for_encryption(plan, session)
            device_module.refuse_changed(session.device)
        if system_answers is not None:
            configure_raspberry_image(plan, session, system_answers, tang)
    finally:
        session.destructor()


def _tell_who_still_asks(session: ImageSession, tang: TangOptions, *, kept: bool) -> None:
    askers = []
    if kept and session.root_is_luks():
        askers.append("by cryptsetup before lim changes the disk")
    if tang.binds():
        askers.append("by clevis near the end")
    if askers:
        ui.last_question_but_the_passphrase(session.root_partition_path, askers)
    else:
        ui.last_question()


def _tell_how_it_starts(plan: ImagePlan, tang: TangOptions) -> None:
    if tang.binds():
        ui.info(write_plan.HOW_IT_STARTS_WITH_TANG)
    elif plan.encrypt_system:
        ui.info(write_plan.HOW_IT_STARTS)


def run_setup(tang: TangOptions) -> None:
    if not system.is_root():
        raise LimError("lim --type image needs root rights.")

    plan = ImagePlan()
    cache.prepare_image_folder(plan)
    device = write_plan.confirm_plan(
        device_module.select_unmounted_device(), write_plan.ERASES_DEVICE
    )
    session = ImageSession(device)
    _choose_image(plan)
    _refuse_tang_without_encryption(plan, tang)
    download_again = questions.ask_download_again(plan)
    disk = _ask_about_the_disk(plan, session)
    system_answers = None
    if _configures_image(plan):
        system_answers = ask_about_the_system(plan, written=disk.written)
    _tell_who_still_asks(session, tang, kept=not disk.written and system_answers is not None)

    if plan.download_url is not None:
        transfer.download_image(plan, again=download_again)
    verify.verify_image(plan)
    _work_on_the_disk(plan, session, disk, system_answers, tang)
    if disk.written or system_answers is not None:
        ui.success(f"{device.path} is ready.")
        _tell_how_it_starts(plan, tang)
    else:
        ui.info(f"Nothing was written to {device.path}.")
