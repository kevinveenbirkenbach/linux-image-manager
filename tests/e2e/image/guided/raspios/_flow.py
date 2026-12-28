import contextlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from tests.e2e._dialog import REPO_ROOT, Outcome, Step
from tests.e2e.fixtures import account
from tests.e2e.image import _answers, _blockdev
from tests.e2e.image._stage import World
from tests.e2e.image.guided import _guided_build, _leftovers

TIMEOUT = 600
PINNED_LIM = Path(__file__).with_name("_pinned_lim.py")


@dataclass(frozen=True)
class Bench:
    world: World
    operator: str

    @property
    def home(self) -> Path:
        return account.HOME_BASE / self.operator

    @property
    def images(self) -> Path:
        return self.home / "Software/Images"

    def public_key(self, name: str, text: str) -> Path:
        path = self.world.workdir / f"{name}.pub"
        path.write_text(text)
        return path

    def order(self, device: str, command: list[str]) -> _guided_build.Order:
        arguments, env = self.world.lim_arguments(command), self.world.lim_env()
        return _guided_build.Order(self.operator, device, arguments, env, TIMEOUT)

    def run(self, command: list[str], steps: list[Step]) -> Outcome:
        return account.run_lim_as(
            self.operator,
            self.world.lim_arguments(command),
            steps=steps,
            env=self.world.lim_env(),
            timeout=TIMEOUT,
        )

    def run_with_own_pins(self, command: list[str], steps: list[Step]) -> Outcome:
        pinned = [str(PINNED_LIM), str(self.world.pins())]
        return account.run_python_as(
            self.operator,
            [*pinned, *self.world.lim_arguments(command)],
            steps=steps,
            env={**self.world.lim_env(), "PYTHONPATH": str(REPO_ROOT)},
            timeout=TIMEOUT,
        )

    def boot_update(self, device: str, flags: list[str]) -> Outcome:
        return self.run(
            ["--type", "boot-update", *flags],
            _answers.boot_update(device, flags),
        )


@contextlib.contextmanager
def bench(world: World, operator: str) -> Iterator[Bench]:
    opened = Bench(world, operator)
    try:
        yield opened
    finally:
        for image in opened.images.glob("*"):
            _blockdev.detach_backed_by(image)


@dataclass(frozen=True)
class Built:
    bench: Bench
    device: str
    backing: Path
    left_before: list[str]


def built(opened: Bench, device: str, backing: Path) -> Built:
    left_before = _leftovers.folders()
    public_key = opened.public_key("id_ed25519", _guided_build.PUBLIC_KEY)
    order = opened.order(device, ["--type", "guided", "--profile", "pi4"])
    _guided_build.run_guided(order, _answers.guided_pi4(device, str(public_key)))
    return Built(opened, device, backing, left_before)
