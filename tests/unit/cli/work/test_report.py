import itertools
from functools import partial

import pytest

from lim import cli
from lim.core import device, runner, ui
from lim.core.errors import LimError
from lim.storage import encrypt
from tests.unit.storage.conftest import PHRASE
from tests.unit.storage.test_setup import RAID1_ANSWERS, SINGLE_ANSWERS

NOTHING = "No disk was changed"
UNDONE = "Everything this run changed is undone"
LEFT = "Left behind: "
ERASES = ("wipefs", "fdisk", "mkfs.vfat", "mkfs.ext4", "mkfs.btrfs")
FAILURES = {"an error": LimError, "a stop": KeyboardInterrupt}
STORAGE = {"single": SINGLE_ANSWERS, "raid1": RAID1_ANSWERS}
STORAGE_FAILURES = {
    f"{command}, {name}": (command, problem)
    for command in STORAGE
    for name, problem in FAILURES.items()
}


def _erases(command: list) -> bool:
    commands = command if isinstance(command[0], list) else [command]
    return any(
        cmd[0] in ERASES or "luksFormat" in cmd or (cmd[0] == "dd" and "of=/dev/" in str(cmd))
        for cmd in commands
    )


@pytest.fixture
def failing(monkeypatch, fake_runner):
    plan = {"position": -1, "steps": 0, "problem": None}

    def step(real, *cmd, **options):
        plan["steps"] += 1
        if plan["steps"] - 1 != plan["position"]:
            return real(*cmd, **options)
        fake_runner.calls.append(("run", [str(part) for part in cmd[0]], None))
        raise plan["problem"]

    def arm() -> None:
        for name in ("run", "output", "succeeds", "pipeline"):
            real = getattr(runner, name)
            monkeypatch.setattr(runner, name, partial(step, real))

    def at(position: int, problem: type[BaseException]) -> None:
        plan.update(position=position, steps=0, problem=problem)
        fake_runner.calls.clear()
        device._unfinished.clear()
        device.overwritten.clear()

    plan["arm"], plan["at"] = arm, at
    return plan


def _next(queue: list[str], _prompt: str) -> str:
    return queue.pop(0)


def _told(capsys, run) -> str | None:
    try:
        run()
    except SystemExit:
        return capsys.readouterr().out
    capsys.readouterr()
    return None


@pytest.mark.parametrize("problem", FAILURES.values(), ids=FAILURES.keys())
def test_guided_and_image_say_after_every_failure_what_happened_to_the_disk(
    dialogue, failing, fake_runner, capsys, problem
):
    answers = list(dialogue.shown), list(dialogue.hidden)
    failing["arm"]()
    seen = set()
    for position in itertools.count():
        dialogue.shown[:], dialogue.hidden[:] = answers
        dialogue.done.clear()
        failing["at"](position, problem)
        said = _told(capsys, dialogue.run)
        if failing["steps"] <= position:
            break
        if said is None:
            continue
        erasing = any(_erases(cmd) for cmd in fake_runner.commands())
        unfinished = [f"/dev/sda {state}" in said for state in (device.ERASED, device.CHANGED)]
        assert (NOTHING in said, any(unfinished)) == (not erasing, erasing), said
        seen.add(erasing)
    assert seen == {False, True}


@pytest.fixture
def erased(monkeypatch, fake_runner):
    def erasing() -> bool:
        return any(_erases(cmd) for cmd in fake_runner.commands())

    monkeypatch.setattr(encrypt, "first_bytes", lambda _path: str(erasing()).encode())
    return erasing


@pytest.mark.usefixtures("block_devices", "staging")
@pytest.mark.parametrize("case", STORAGE_FAILURES.values(), ids=STORAGE_FAILURES.keys())
def test_single_and_raid1_say_after_every_failure_what_is_left(
    failing, erased, capsys, monkeypatch, case
):
    command, problem = case
    monkeypatch.setattr(cli.system, "ensure_root", lambda: None)
    failing["arm"]()
    seen = set()
    for position in itertools.count():
        queue = list(STORAGE[command])
        for asking in ("ask", "ask_secret"):
            monkeypatch.setattr(ui, asking, partial(_next, queue))
        failing["at"](position, problem)
        said = _told(capsys, lambda: cli.main(["--type", command, "--auto-confirm"]))
        if failing["steps"] <= position:
            break
        if said is None:
            continue
        assert PHRASE not in said
        nothing_is_left = (NOTHING in said or UNDONE in said) and LEFT not in said
        assert (nothing_is_left, LEFT in said) == (not erased(), erased()), said
        seen.add(erased())
    assert seen == {False, True}
