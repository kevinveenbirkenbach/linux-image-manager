from lim.core import runner
from lim.image.acquire.verify import verify_checksum
from lim.image.session import ImageSession, chroot_bash

SCRIPT_URL = (
    "https://raw.githubusercontent.com/RetroFlag/retroflag-picase/"
    "fb69441f66a94c68b8362e5f9e79ce9cc50a671d/SafeShutdown_gpi.py"
)
SCRIPT_SHA256 = "db1763202939248f3dfbe681b82fe75c96f9f417a6e5bc9ca95ea5cb936fa8bf"
TARGET = "/opt/RetroFlag/SafeShutdown.py"
RC_LINE = f"sudo python3 {TARGET} &"
RC_SED = "s|^exit 0|" + RC_LINE.replace("&", r"\&") + r"\n&|"
HEREDOC_END = "LIM_RETROFLAG_EOF"


def install_shutdown_script(session: ImageSession) -> None:
    script = session.working_folder / "SafeShutdown.py"
    runner.run(
        ["wget", "-q", "-O", str(script), SCRIPT_URL],
        error_msg=f"Downloading {SCRIPT_URL} failed.",
    )
    verify_checksum(script, SCRIPT_SHA256)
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
