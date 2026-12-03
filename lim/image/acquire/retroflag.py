from lim import catalog
from lim.core import runner
from lim.image.acquire.verify import verify_checksum
from lim.image.session import ImageSession, chroot_bash

TARGET = "/opt/RetroFlag/SafeShutdown.py"
RC_LINE = f"sudo python3 {TARGET} &"
RC_SED = "s|^exit 0|" + RC_LINE.replace("&", r"\&") + r"\n&|"
HEREDOC_END = "LIM_RETROFLAG_EOF"


def install_shutdown_script(session: ImageSession) -> None:
    pin = catalog.retroflag_script()
    script = session.working_folder / "SafeShutdown.py"
    runner.run(
        ["wget", "-q", "-O", str(script), pin["url"]],
        error_msg=f"Downloading {pin['url']} failed.",
    )
    verify_checksum(script, pin["sha256"])
    content = script.read_text().rstrip("\n")
    chroot_bash(
        session.root_mount_path,
        "apt-get update -y\n"
        "apt-get install -y python3-gpiozero\n"
        "install -d -m 0755 /opt/RetroFlag\n"
        f"cat > {TARGET} <<'{HEREDOC_END}'\n{content}\n{HEREDOC_END}\n"
        f"chmod 0755 {TARGET}\n"
        f"grep -qF '{RC_LINE}' /etc/rc.local || "
        f"sed -i -e '{RC_SED}' /etc/rc.local\n",
        error_msg="The RetroFlag procedures failed.",
    )
