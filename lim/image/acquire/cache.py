import os
import pwd
from pathlib import Path

from lim.core import ui
from lim.image.plan import ImagePlan


def prepare_image_folder(plan: ImagePlan) -> str:
    host_user = (
        os.environ.get("SUDO_USER") or "root"  # nocheck: clean.default-value -- not run via sudo
    )
    try:
        home = Path(pwd.getpwnam(host_user).pw_dir)
    except KeyError:
        host_user, home = "root", Path("/root")
    plan.image_folder = home / "Software/Images"
    plan.image_folder.mkdir(parents=True, exist_ok=True)
    ui.info(f"Images are cached in {plan.image_folder}.")
    return host_user
