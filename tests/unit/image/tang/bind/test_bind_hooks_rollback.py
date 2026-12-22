import pytest

from lim.core import runner, system
from lim.core.errors import LimError
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.initramfs.update import run as boot_update
from lim.image.security.tang import flow
from tests.unit.image.initramfs.boot_update_image import build_image, make_options

FSTAB = "/dev/mapper/x / ext4 defaults 0 1\n/dev/mmcblk0p1 /boot vfat defaults 0 2\n"
DROP_IN = "etc/mkinitcpio.conf.d/10-hooks.conf"


def _arch(tmp_path):
    session = build_image(tmp_path, InitramfsToolsBackend())
    drop_in = session.root_mount_path / DROP_IN
    drop_in.parent.mkdir(parents=True)
    drop_in.write_text("HOOKS=(base udev netconf dropbear encryptssh filesystems)\n")
    return session, MkinitcpioBackend()


def _debian(tmp_path):
    backend = InitramfsToolsBackend()
    return build_image(tmp_path, backend), backend


def _tree(root):
    found = {}
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if path.is_symlink():
            found[name] = path.readlink()
        elif path.is_file():
            found[name] = path.read_bytes()
    return found


@pytest.fixture
def writing(monkeypatch, tmp_path, fake_runner, luks, local_install):
    install = runner.run

    def run(cmd, **options):
        parts = [str(part) for part in cmd]
        if "luks" in parts:
            return luks.run(parts, **options)
        if parts[0] in ("install", "ln"):
            return install(parts, **options)
        return fake_runner.run(parts, **options)

    monkeypatch.setattr(runner, "run", run)
    monkeypatch.setattr(system, "real_home", lambda: tmp_path / "home")
    monkeypatch.setattr(flow, "install_packages", lambda *_args: None)
    return luks


@pytest.mark.parametrize("build", [_debian, _arch])
def test_a_failed_first_bind_leaves_the_root_as_it_was(
    build, writing, tmp_path, bind, wireguard_config
):
    session, backend = build(tmp_path)
    root = session.root_mount_path
    (root / "etc/fstab").write_text(FSTAB)
    before = _tree(root)
    writing.failing.add("bind")
    with pytest.raises(LimError, match="restored the backup"):
        boot_update.update_image(make_options(), session, backend, bind(wireguard_config))
    assert _tree(root) == before
