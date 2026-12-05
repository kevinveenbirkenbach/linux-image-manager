from pathlib import Path

from lim import catalog
from lim.core import fsutil, runner
from lim.core.errors import LimError
from lim.image.acquire.verify import verify_checksum
from lim.image.session import ImageSession, chroot_run

TARGET = "/opt/RetroFlag/SafeShutdown.py"
RC_LINE = f"sudo python3 {TARGET} &"


def _start_on_boot(root: Path) -> None:
    rc_local = root / "etc/rc.local"
    fsutil.refuse_symlinks(root, rc_local)
    if not rc_local.is_file():
        raise LimError(f"The RetroFlag procedures failed: {rc_local} is missing.")
    lines = rc_local.read_text().splitlines(keepends=True)
    if any(RC_LINE in line for line in lines):
        return
    started = [f"{RC_LINE}\n{line}" if line.startswith("exit 0") else line for line in lines]
    rc_local.write_text("".join(started))


def install_shutdown_script(session: ImageSession) -> None:
    pin = catalog.retroflag_script()
    script = session.working_folder / "SafeShutdown.py"
    runner.run(
        ["wget", "-q", "-O", str(script), pin["url"]],
        error_msg=f"Downloading {pin['url']} failed.",
    )
    verify_checksum(script, pin["sha256"])
    target = session.root_mount_path / TARGET.lstrip("/")
    fsutil.refuse_symlinks(session.root_mount_path, target)
    runner.run(["install", "-D", "-m", "0755", str(script), str(target)], sudo=True)
    for argv in (["apt-get", "update", "-y"], ["apt-get", "install", "-y", "python3-gpiozero"]):
        chroot_run(session.root_mount_path, argv, error_msg="The RetroFlag procedures failed.")
    _start_on_boot(session.root_mount_path)
