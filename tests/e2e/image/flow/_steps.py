import contextlib

from tests._keys import PUBLIC_KEY
from tests.e2e._dialog import MAIN_PATH, run_lim
from tests.e2e.image import _answers, _blockdev, _stage
from tests.e2e.image.source import _artifacts

FLOW_TIMEOUT = 900
NEW_KEY = "ssh-ed25519 AAAA-second-unlock-key lim-e2e-new\n"


def flash(world, steps):
    outcome = world.converse(["--type", "image"], steps, FLOW_TIMEOUT)
    assert outcome.returncode == 0, outcome.output
    return outcome


def flash_arch(world, target, folder, tools, tor):
    _stage.publish_rootfs(world, folder, tools)
    public_key = folder / "id_ed25519.pub"
    public_key.write_text(PUBLIC_KEY)
    return flash(world, _answers.arch_image(target, str(public_key), tor))


def boot_update(world, target, home, flags):
    home.mkdir(exist_ok=True)
    return run_lim(
        world.lim_arguments(["--type", "boot-update", *flags]),
        main_path=MAIN_PATH,
        steps=_answers.boot_update(target, flags),
        env={**world.lim_env(), "HOME": str(home)},
        timeout=FLOW_TIMEOUT,
    )


@contextlib.contextmanager
def copied_root(target, mountpoint):
    root_partition = f"{target}p2"
    assert _blockdev.is_luks(root_partition)
    mapper_name = f"lim-e2e-check-{target.removeprefix('/dev/')}"
    with (
        _blockdev.unlocked(root_partition, _answers.LUKS_PHRASE, mapper_name) as mapper,
        _blockdev.mounted(mapper, mountpoint) as root,
    ):
        release = "etc/lim-e2e-release"
        assert (root / release).read_bytes() == (_artifacts.ROOTFS / release).read_bytes()
        assert not (root / _artifacts.STOCK_HOST_KEY).exists()
        yield root
