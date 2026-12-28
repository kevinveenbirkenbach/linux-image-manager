import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from tests.e2e.fixtures import account
from tests.e2e.image import _answers, _blockdev, _stage
from tests.e2e.image.guided import _guided_build
from tests.e2e.image.guided.weekly import _build
from tests.e2e.image.guided.weekly.checks import _disk, _systems
from tests.e2e.image.source import _artifacts

BUILD_TIMEOUT = 600
CARD_SIZE = 1 << 30
LUKS_FORMAT = ["cryptsetup", "luksFormat", "--batch-mode", "--pbkdf", "pbkdf2", "--key-file", "-"]
PRIVATE_KEY = "stand-in private key"
WRONG_UUID = "0badcafe-0000-4000-8000-00000badcafe"


def partition(device: str) -> None:
    done = _blockdev.run(["sfdisk", "--quiet", device], _artifacts.PARTITION_SCRIPT.encode())
    done.check_returncode()
    _blockdev.value(["udevadm", "settle"])


def encrypt(device: str, passphrase: str) -> None:
    _blockdev.run([*LUKS_FORMAT, device], passphrase.encode()).check_returncode()


def order(
    operator: str, device: str, world: _stage.World, options: tuple[str, ...]
) -> _guided_build.Order:
    arguments = world.lim_arguments([*options])
    return _guided_build.Order(operator, device, arguments, world.lim_env(), BUILD_TIMEOUT)


def tools_with(replacement: Path) -> list[Path]:
    kept = [tool for tool in _artifacts.stand_ins() if tool.stem != replacement.stem]
    return [*kept, replacement]


def copied(finished: _disk.Finished, folder: Path) -> _disk.Finished:
    boot = shutil.copytree(finished.disk.boot, folder / "boot")
    root = shutil.copytree(finished.disk.root, folder / "root", symlinks=True)
    known_hosts = Path(shutil.copy(finished.known_hosts, folder / "known_hosts"))
    own = replace(finished.disk, boot=boot, root=root)
    return replace(finished, disk=own, known_hosts=known_hosts)


def rewrite(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))


def take_out(image: Path, member: str) -> None:
    changed = image.with_suffix(".new")
    options = ["--format", "newc", "--exclude", member]
    _blockdev.value(["bsdtar", "-cf", str(changed), *options, f"@{image}"])
    changed.replace(image)


def refusal(finished: _disk.Finished) -> str:
    with pytest.raises(AssertionError) as refused:
        _disk.assert_complete(finished)
    return str(refused.value)


def _finished(placed: _guided_build.Order, folder: Path) -> _disk.Finished:
    public_key = folder / "id_ed25519.pub"
    public_key.write_text(_guided_build.PUBLIC_KEY)
    steps = _answers.guided_arch(placed.target, str(public_key))
    _build.assert_nothing_is_left(placed.target, _build.run(placed, steps))
    with _disk.opened(_systems.ARCH, placed, folder) as finished:
        _guided_build.assert_unlock_target_saved(placed.operator, finished.disk.luks_uuid)
        return copied(finished, folder / "copy")


def built(folder: Path) -> _disk.Finished:
    with (
        _stage.signing_key("signer") as signer,
        _stage.opened_world(signer, folder) as world,
        _blockdev.loop_device(folder / "card.img", CARD_SIZE) as device,
        account.throwaway() as operator,
    ):
        _stage.publish_rootfs(world, folder, _artifacts.stand_ins())
        return _finished(order(operator, device, world, ()), folder)
