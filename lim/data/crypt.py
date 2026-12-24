from lim import config
from lim.core import runner, ui


def unlock() -> None:
    if not config.DECRYPTED_PATH.is_dir():
        config.DECRYPTED_PATH.mkdir()
    ui.info(f"Unlocking {config.ENCRYPTED_PATH}...")
    runner.run(["encfs", str(config.ENCRYPTED_PATH), str(config.DECRYPTED_PATH)])
    ui.warning(f"Your data is readable in {config.DECRYPTED_PATH} until you run: lim --type lock")


def lock() -> None:
    ui.info(f"Locking {config.DECRYPTED_PATH}...")
    runner.run(
        ["fusermount", "-u", str(config.DECRYPTED_PATH)],
        error_msg=f"{config.DECRYPTED_PATH} could not be locked: it is not unlocked, or a "
        "program still uses its files.",
    )
    config.DECRYPTED_PATH.rmdir()
    ui.success("Your data is locked.")
