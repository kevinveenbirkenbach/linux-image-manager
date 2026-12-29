import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from lim.image.initramfs import mkinitcpio_hooks
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.security.tang import config as tang_config
from tests.unit.image.tang.conftest import ONION, WG_TEXT

FIXTURES = Path(__file__).parents[4] / "fixtures"
PATHS_IN_THE_IMAGE = re.compile(r"(?<==)/etc/lim/tang(?!\S)|/usr/share/initramfs-tools/")
AUTHORIZATION = f"etc/lim/tor-auth/{ONION.removesuffix('.onion')}.auth_private"
UNLOCK = {
    "etc/lim/transport-config",
    "etc/lim/tang-transport.sh",
    "etc/lim/tang-unlock.sh",
    "usr/bin/clevis-luks-pass",
}
OWN = {
    "wireguard": {"etc/lim/wg0.conf", "usr/bin/wg", "usr/bin/ip", "usr/lib/modules/wireguard.ko"},
    "tor": {AUTHORIZATION, "etc/lim/tor-client-torrc", "etc/lim/proxy.env", "usr/bin/tor"},
}
SECRETS = {
    "wireguard": ("etc/lim/wg0.conf", WG_TEXT),
    "tor": (AUTHORIZATION, "descriptor:x25519:KEY"),
}
HOOKS = {"lim-tang-transport", "lim-tang-unlock"}


def _in_the_image(script, root, scratch):
    staged = scratch / script.name
    staged.write_text(
        PATHS_IN_THE_IMAGE.sub(lambda match: f"{root}{match.group(0)}", script.read_text())
    )
    return staged


def _build(command, target, variable):
    path = f"{Path(__file__).parents[1] / 'fixtures/bin'}:{os.environ['PATH']}"
    environment = {"PATH": path, variable: str(target)}
    subprocess.run([*map(str, command)], check=True, capture_output=True, env=environment)


def _by_initramfs_tools(root, target, scratch):
    functions = root / "usr/share/initramfs-tools/hook-functions"
    functions.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(FIXTURES / "initramfs-tools/build-functions", functions)
    settings = root / "etc/initramfs-tools"
    if (settings / "scripts").is_dir():
        shutil.copytree(settings / "scripts", target / "scripts")
    for hook in settings.glob("hooks/*"):
        _build(["sh", _in_the_image(hook, root, scratch)], target, "DESTDIR")


def _by_mkinitcpio(root, target, scratch):
    _, (path, array) = mkinitcpio_hooks.effective_hooks(root)
    names = [name for name in mkinitcpio_hooks.hook_names(array, path) if name.startswith("lim-")]
    installed = [root / "etc/initcpio/install" / name for name in names]
    own = [_in_the_image(script, root, scratch) for script in installed]
    hooks = root / "etc/initcpio/hooks"
    _build(["bash", FIXTURES / "initcpio/build.sh", hooks, *own], target, "BUILDROOT")


@pytest.fixture(params=["wireguard", "tor"])
def transport(request):
    return request.param


@pytest.fixture
def config(request, transport):
    return request.getfixturevalue(f"{transport}_config")


@pytest.fixture(
    params=[(InitramfsToolsBackend, _by_initramfs_tools), (MkinitcpioBackend, _by_mkinitcpio)],
    ids=["initramfs-tools", "mkinitcpio"],
)
def image(request, tmp_path, config, write_config, local_install):
    backend_type, builder = request.param
    backend, root = backend_type(), tmp_path / "root"
    (root / "etc").mkdir(parents=True)
    (root / "etc/mkinitcpio.conf").write_text("HOOKS=(base netconf dropbear encryptssh)\n")

    def install():
        path = write_config(config, 0o600)
        backend.install_tang_transport(root, tang_config.load(path), path)
        assert local_install

    def built(name):
        target, scratch = tmp_path / name, tmp_path / f"{name}-scripts"
        target.mkdir()
        scratch.mkdir()
        builder(root, target, scratch)
        return target

    return install, built, lambda: backend.remove_tang_transport(root)


def _files(initramfs):
    return {str(path.relative_to(initramfs)) for path in initramfs.rglob("*") if path.is_file()}


def test_the_initramfs_holds_the_clevis_hook_and_only_its_own_transport(image, transport):
    install, built, _ = image
    install()
    initramfs = built("initramfs")
    files = _files(initramfs)
    [foreign] = [pieces for name, pieces in OWN.items() if name != transport]
    assert UNLOCK | OWN[transport] <= files
    assert files & foreign == set()
    assert {Path(name).name for name in files} >= HOOKS
    secret, text = SECRETS[transport]
    assert text in (initramfs / secret).read_text()
    for private in (secret, "etc/lim/transport-config"):
        assert (initramfs / private).stat().st_mode & 0o077 == 0


def test_the_next_initramfs_holds_nothing_of_a_removed_transport(image):
    install, built, remove = image
    before = _files(built("before"))
    install()
    assert _files(built("bound")) - before
    remove()
    assert _files(built("removed")) == before
