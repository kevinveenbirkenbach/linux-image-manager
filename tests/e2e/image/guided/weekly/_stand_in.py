import shutil
from dataclasses import replace
from pathlib import Path

from tests.e2e.fixtures import account
from tests.e2e.image import blockdev, stage
from tests.e2e.image.guided import build
from tests.e2e.image.guided.weekly import _build
from tests.e2e.image.guided.weekly.checks import _disk
from tests.e2e.image.source import artifacts

BUILD_TIMEOUT = 600
CARD_SIZE = 1 << 30
LUKS_FORMAT = ["cryptsetup", "luksFormat", "--batch-mode", "--pbkdf", "pbkdf2", "--key-file", "-"]
PRIVATE_KEY = "stand-in private key"


def partition(device: str) -> None:
    done = blockdev.run(["sfdisk", "--quiet", device], artifacts.PARTITION_SCRIPT.encode())
    done.check_returncode()
    blockdev.value(["udevadm", "settle"])


def encrypt(device: str, passphrase: str) -> None:
    blockdev.run([*LUKS_FORMAT, device], passphrase.encode()).check_returncode()


def order(operator: str, device: str, world: stage.World) -> build.Order:
    return build.Order(operator, device, world.lim_arguments([]), world.lim_env(), BUILD_TIMEOUT)


def tools_with(replacement: Path) -> list[Path]:
    kept = [tool for tool in artifacts.stand_ins() if tool.stem != replacement.stem]
    return [*kept, replacement]


def copied(finished: _disk.Finished, folder: Path) -> _disk.Finished:
    boot = shutil.copytree(finished.disk.boot, folder / "boot")
    root = shutil.copytree(finished.disk.root, folder / "root", symlinks=True)
    known_hosts = Path(shutil.copy(finished.known_hosts, folder / "known_hosts"))
    own = replace(finished.disk, boot=boot, root=root)
    return replace(finished, disk=own, known_hosts=known_hosts)


def _finished(placed: build.Order, folder: Path) -> _disk.Finished:
    public_key = folder / "id_ed25519.pub"
    public_key.write_text(build.PUBLIC_KEY)
    _build.assert_nothing_is_left(placed.target, _build.run(placed, public_key))
    with _disk.opened(placed, folder) as finished:
        build.assert_unlock_target_saved(placed.operator, finished.disk.luks_uuid)
        return copied(finished, folder / "copy")


def built(folder: Path) -> _disk.Finished:
    with (
        stage.signing_key("signer") as signer,
        stage.opened_world(signer, folder) as world,
        blockdev.loop_device(folder / "card.img", CARD_SIZE) as device,
        account.throwaway() as operator,
    ):
        stage.publish_rootfs(world, folder, artifacts.stand_ins())
        return _finished(order(operator, device, world), folder)
