from pathlib import Path

from lim.core import runner, ui
from lim.core.errors import LimError


def attach(image_path: Path) -> str:
    ui.info(f"Attaching {image_path} as a loop device...")
    loop = runner.output(
        ["losetup", "-Pf", "--show", str(image_path)],
        sudo=True,
        error_msg=f"Attaching {image_path} as a loop device failed.",
    ).strip()
    if not loop:
        raise LimError(f"losetup returned no device for {image_path}.")
    return loop


def detach(loop: str) -> None:
    runner.run(["losetup", "-d", loop], sudo=True, check=False)


def partition(loop: str, number: int) -> str:
    return f"{loop}p{number}"
