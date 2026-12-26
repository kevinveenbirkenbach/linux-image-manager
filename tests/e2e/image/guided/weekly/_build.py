import re
from pathlib import Path

from tests.e2e.fixtures import account
from tests.e2e.image import answers
from tests.e2e.image.guided import build, leftovers
from tests.e2e.image.guided.weekly import _steps

WORKING_FOLDER = re.compile(r"(/\S+/linux-image-manager-\w+)/root\b")
LINKS = ("cwd", "exe", "root")


def _left_open(device: str) -> list[str]:
    mapped = [f"the open mapping {line}" for line in leftovers.mappings(device)]
    return [*mapped, *(f"the mount {place}" for place in leftovers.mounts(device))]


def run(order: build.Order, public_key: Path) -> str:
    try:
        steps = answers.guided_arch(order.target, str(public_key))
        output = build.run_guided(order, steps)
    except AssertionError as failure:
        print(failure)
        left = "".join(f", it left {thing}" for thing in _left_open(order.target))
        raise AssertionError(f"{_steps.named_failure(str(failure))}{left}") from None
    print(output)
    return output


def downloaded_image(operator: str) -> Path:
    images = list((account.HOME_BASE / operator / "Software/Images").glob("*.tar.gz"))
    assert len(images) == 1, f"lim keeps {len(images)} images of this build: {images}"
    return images[0]


def _working_folder(output: str) -> str:
    folders = set(WORKING_FOLDER.findall(output))
    assert len(folders) == 1, f"lim named {len(folders)} working folders: {sorted(folders)}"
    return folders.pop()


def _mounts_below(folder: str) -> list[str]:
    targets = [line.split()[1] for line in Path("/proc/self/mounts").read_text().splitlines()]
    return [f"the mount {target}" for target in targets if target.startswith(f"{folder}/")]


def _is_below(folder: str, link: Path) -> bool:
    try:
        return f"{link.readlink()}/".startswith(f"{folder}/")
    except OSError:
        return False


def _processes_below(folder: str) -> list[str]:
    numbered = [entry for entry in Path("/proc").iterdir() if entry.name.isdigit()]
    return [
        f"the process {entry.name}"
        for entry in numbered
        if any(_is_below(folder, entry / link) for link in LINKS)
    ]


def assert_nothing_is_left(device: str, output: str) -> None:
    folder = _working_folder(output)
    left = [*_left_open(device), *_mounts_below(folder), *_processes_below(folder)]
    assert not left, f"lim left on this machine: {', '.join(left)}"
