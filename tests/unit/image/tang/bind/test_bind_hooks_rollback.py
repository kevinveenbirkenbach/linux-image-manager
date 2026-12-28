from dataclasses import replace

import pytest

from lim.core import runner, system
from lim.core.errors import LimError
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.initramfs.update import run as boot_update
from lim.image.security import package_hooks
from lim.image.security.tang import config as tang_config
from lim.image.security.tang import flow
from lim.image.security.tang.options import NO_TANG
from tests.unit.image.initramfs._boot_update_image import (
    build_image,
    make_options,
    writes_images,
)

FSTAB = "/dev/mapper/x / ext4 defaults 0 1\n/dev/mmcblk0p1 /boot vfat defaults 0 2\n"
DROP_IN = "etc/mkinitcpio.conf.d/10-hooks.conf"
WATCHER = f"{package_hooks.TAMPER_PACKAGE}/watcher.py"
REMOVAL = replace(NO_TANG, remove=True)
pytestmark = pytest.mark.usefixtures("writing")


def _arch(tmp_path):
    session = build_image(tmp_path, InitramfsToolsBackend())
    drop_in = session.root_mount_path / DROP_IN
    drop_in.parent.mkdir(parents=True)
    drop_in.write_text("HOOKS=(base udev netconf dropbear encryptssh filesystems)\n")
    (session.boot_mount_path / "initramfs-linux.img").write_bytes(b"old initramfs")
    backend = MkinitcpioBackend()
    backend.rebuild_initramfs = writes_images(backend, session, backend.rebuild_initramfs)
    return session, backend


def _debian(tmp_path):
    backend = InitramfsToolsBackend()
    return build_image(tmp_path, backend), backend


def _tree(root):
    found = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or path.is_file():
            content = path.readlink() if path.is_symlink() else path.read_bytes()
            found[path.relative_to(root).as_posix()] = (path.lstat().st_mode, content)
    return found


@pytest.fixture
def writing(request, monkeypatch, tmp_path, fake_runner, luks):
    request.getfixturevalue("local_install")
    install = runner.run

    def run(cmd, **options):
        parts = [str(part) for part in cmd]
        if "luks" in parts:
            return luks.run(parts, **options)
        if parts[0] in ("install", "ln"):
            return install(parts, **options)
        return fake_runner.run(parts, **options)

    def output(cmd, **options):
        parts = [str(part) for part in cmd]
        target = luks if "luks" in parts or "luksDump" in parts else fake_runner
        return target.output(parts, **options)

    monkeypatch.setattr(runner, "run", run)
    monkeypatch.setattr(runner, "output", output)
    monkeypatch.setattr(system, "real_home", lambda: tmp_path / "home")
    monkeypatch.setattr(flow, "install_packages", lambda *_args: None)
    return luks


@pytest.fixture(params=[_debian, _arch])
def image(request, tmp_path):
    session, backend = request.param(tmp_path)
    (session.root_mount_path / "etc/fstab").write_text(FSTAB)
    return session, backend


def test_a_failed_first_bind_leaves_the_root_as_it_was(image, writing, bind, wireguard_config):
    session, backend = image
    before = _tree(session.root_mount_path)
    writing.failing.add("bind")
    with pytest.raises(LimError, match="restored the backup"):
        boot_update.update_image(make_options(), session, backend, bind(wireguard_config))
    assert _tree(session.root_mount_path) == before


@pytest.fixture
def outdated(image, bind, wireguard_config):
    session, backend = image
    boot_update.update_image(make_options(), session, backend, bind(wireguard_config))
    module = session.root_mount_path / package_hooks.MODULE_DIR / "lim" / WATCHER
    module.write_text("boot check of an earlier lim\n")
    return session, backend, module


def test_a_failed_removal_leaves_the_root_as_it_was(outdated, monkeypatch):
    session, backend, _ = outdated

    def fail(_root):
        raise OSError("rebuild failed")

    bound = _tree(session.root_mount_path)
    monkeypatch.setattr(backend, "rebuild_initramfs", fail)
    with pytest.raises(LimError, match="restored the backup"):
        boot_update.update_image(make_options(), session, backend, REMOVAL)
    assert _tree(session.root_mount_path) == bound


def test_the_removal_brings_the_boot_check_up_to_date(outdated):
    session, backend, module = outdated
    boot_update.update_image(make_options(), session, backend, REMOVAL)
    assert module.read_bytes() == (package_hooks.LIM_SOURCE / WATCHER).read_bytes()


def test_the_removal_adds_no_boot_check_to_an_image_without_one(image):
    session, backend = image
    boot_update.update_image(make_options(), session, backend, REMOVAL)
    assert not (session.root_mount_path / package_hooks.MODULE_DIR).exists()


@pytest.mark.parametrize("config", ["wireguard_config", "tor_config"])
def test_the_removal_takes_out_every_file_and_hook_of_the_transport(
    image, request, write_config, config
):
    session, backend = image
    root = session.root_mount_path
    before = _tree(root)
    path = write_config(request.getfixturevalue(config), 0o600)
    backend.install_tang_transport(root, tang_config.load(path), path)
    assert _tree(root) != before
    backend.remove_tang_transport(root)
    assert _tree(root) == before
