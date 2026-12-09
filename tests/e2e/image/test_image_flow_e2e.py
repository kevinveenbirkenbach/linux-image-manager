import contextlib
import hashlib

import pytest

from lim.image.initramfs.update import backup
from tests.e2e.dialog import MAIN_PATH, Step, run_lim
from tests.e2e.image import answers, blockdev, prerequisites
from tests.e2e.image.source import artifacts

pytestmark = [
    pytest.mark.e2e_root,
    prerequisites.root_tools(),
    pytest.mark.usefixtures("image_cache"),
]

FLOW_TIMEOUT = 900
PUBLIC_KEY = "ssh-ed25519 AAAA-stand-in-public-key lim-e2e\n"
NEW_KEY = "ssh-ed25519 AAAA-second-unlock-key lim-e2e-new\n"


def _flash(world, steps):
    outcome = world.converse(["--type", "image"], steps, FLOW_TIMEOUT)
    assert outcome.returncode == 0, outcome.output
    return outcome


def _flash_arch(world, target, folder):
    tarball = artifacts.rootfs_tarball(folder / "rootfs.tar.gz", artifacts.static_busybox())
    world.publish_arch(tarball.read_bytes(), tarball.read_bytes(), world.signer)
    public_key = folder / "id_ed25519.pub"
    public_key.write_text(PUBLIC_KEY)
    return _flash(world, answers.arch_image(target, str(public_key)))


def _boot_update(world, target, home, flags):
    home.mkdir(exist_ok=True)
    steps = [
        Step("name of the device", target.removeprefix("/dev/")),
        Step("luksOpen", answers.LUKS_PHRASE),
    ]
    return run_lim(
        world.lim_arguments(["--type", "boot-update", *flags]),
        main_path=MAIN_PATH,
        steps=steps,
        env={**world.lim_env(), "HOME": str(home)},
        timeout=FLOW_TIMEOUT,
    )


@contextlib.contextmanager
def _copied_root(target, mountpoint):
    root_partition = f"{target}p2"
    assert blockdev.is_luks(root_partition)
    mapper_name = f"lim-e2e-check-{target.removeprefix('/dev/')}"
    with (
        blockdev.unlocked(root_partition, answers.LUKS_PHRASE, mapper_name) as mapper,
        blockdev.mounted(mapper, mountpoint) as root,
    ):
        release = "etc/lim-e2e-release"
        assert (root / release).read_bytes() == (artifacts.ROOTFS / release).read_bytes()
        assert not (root / artifacts.STOCK_HOST_KEY).exists()
        yield root


def _digest(tree):
    return {
        str(path.relative_to(tree)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(tree.rglob("*"))
        if path.is_file() and not path.is_symlink()
    }


def _snapshot(target, tmp_path, label):
    with blockdev.mounted(f"{target}p1", tmp_path / f"{label}-boot") as boot:
        boot_files = _digest(boot)
    with _copied_root(target, tmp_path / f"{label}-root") as root:
        return boot_files, _digest(root)


@prerequisites.raspberry_chroot()
def test_signed_arch_tarball_lands_on_a_luks_root_with_the_pi_configured(world, target, tmp_path):
    _flash_arch(world, target, tmp_path)

    assert world.downloaded() == [world.arch_image, f"{world.arch_image}.sig"]
    assert world.mirror.key_lookups()
    luks_uuid = blockdev.uuid(f"{target}p2")
    boot_uuid = blockdev.uuid(f"{target}p1")
    with blockdev.mounted(f"{target}p1", tmp_path / "boot") as boot:
        assert f"cryptdevice=UUID={luks_uuid}:" in (boot / "cmdline.txt").read_text()
        assert (boot / "config.txt").read_bytes() == (
            artifacts.ROOTFS / "boot/config.txt"
        ).read_bytes()
    with _copied_root(target, tmp_path / "root") as root:
        assert not list((root / "boot").iterdir())
        assert (root / "etc/hostname").read_text().strip() == answers.HOSTNAME
        assert (root / "etc/sudoers.d/alarm").is_file()
        assert (root / "home/alarm/.ssh/authorized_keys").read_text() == PUBLIC_KEY
        assert (root / "etc/dropbear/root_key").read_text() == PUBLIC_KEY
        assert f"UUID={luks_uuid} none luks" in (root / "etc/crypttab").read_text()
        fstab = (root / "etc/fstab").read_text()
        assert f"UUID={luks_uuid}" in fstab
        assert f"UUID={boot_uuid}" in fstab
        assert "encryptssh" in (root / "etc/mkinitcpio.conf").read_text()
        assert "mkinitcpio -vP" in (root / artifacts.TOOL_LOG).read_text()


def test_checksummed_disk_image_is_copied_into_a_luks_root(world, target, tmp_path):
    image = artifacts.disk_image_xz(tmp_path / "disk.img.xz", tmp_path).read_bytes()
    world.publish_disk(image, image)

    _flash(world, answers.disk_image(target))

    assert world.downloaded() == [world.disk_image]
    boot_uuid = blockdev.uuid(f"{target}p1")
    with blockdev.mounted(f"{target}p1", tmp_path / "boot") as boot:
        assert (boot / "cmdline.txt").read_bytes() == (
            artifacts.ROOTFS / "boot/cmdline.txt"
        ).read_bytes()
    with _copied_root(target, tmp_path / "root") as root:
        assert (root / "etc/fstab").read_text().split()[0] == f"UUID={boot_uuid}"


@prerequisites.raspberry_chroot()
def test_boot_update_adds_a_key_once_and_check_turns_current(world, target, tmp_path):
    _flash_arch(world, target, tmp_path)
    new_key = tmp_path / "new.pub"
    new_key.write_text(NEW_KEY)
    home = tmp_path / "home"

    before = _snapshot(target, tmp_path, "before")
    pending = _boot_update(world, target, home, ["--check", "--authorized-key", str(new_key)])
    assert pending.returncode == 1, pending.output
    assert "changed  /etc/dropbear/root_key" in pending.output
    assert _snapshot(target, tmp_path, "after-check") == before

    for _ in range(2):
        outcome = _boot_update(world, target, home, ["--authorized-key", str(new_key)])
        assert outcome.returncode == 0, outcome.output
    current = _boot_update(world, target, home, ["--check", "--authorized-key", str(new_key)])
    assert current.returncode == 0, current.output

    with _copied_root(target, tmp_path / "root") as root:
        assert (root / "etc/dropbear/root_key").read_text() == PUBLIC_KEY + NEW_KEY
        assert (root / "etc/dropbear/root_key").stat().st_mode & 0o777 == 0o600
        assert (root / artifacts.TOOL_LOG).read_text().count("mkinitcpio -vP") == 3
    backups = sorted((home / backup.BACKUPS_SUBPATH / answers.HOSTNAME).iterdir())
    assert len(backups) == 2
    assert all(entry.stat().st_mode & 0o777 == 0o700 for entry in backups)


@prerequisites.raspberry_chroot()
def test_boot_update_restores_the_backup_after_a_failed_tor_setup(world, target, tmp_path):
    _flash_arch(world, target, tmp_path)
    new_key = tmp_path / "new.pub"
    new_key.write_text(NEW_KEY)

    outcome = _boot_update(
        world, target, tmp_path / "home", ["--authorized-key", str(new_key), "--add-tor-unlock"]
    )

    assert outcome.returncode == 1, outcome.output
    assert "restored the backup" in outcome.output
    with _copied_root(target, tmp_path / "after") as root:
        assert (root / "etc/dropbear/root_key").read_text() == PUBLIC_KEY
