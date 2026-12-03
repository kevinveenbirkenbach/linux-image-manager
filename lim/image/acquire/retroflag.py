from lim import catalog
from lim.core import fsutil, runner
from lim.image.acquire.verify import verify_checksum
from lim.image.session import ImageSession, chroot_bash

TARGET = "/opt/RetroFlag/SafeShutdown.py"
RC_LINE = f"sudo python3 {TARGET} &"
RC_SED = "s|^exit 0|" + RC_LINE.replace("&", r"\&") + r"\n&|"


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
    chroot_bash(
        session.root_mount_path,
        "apt-get update -y\n"
        "apt-get install -y python3-gpiozero\n"
        f"grep -qF '{RC_LINE}' /etc/rc.local || "
        f"sed -i -e '{RC_SED}' /etc/rc.local\n",
        error_msg="The RetroFlag procedures failed.",
    )
