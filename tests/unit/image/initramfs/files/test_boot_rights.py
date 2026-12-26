from pathlib import Path

import pytest

from lim.core.errors import LimError
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.update import files, running
from lim.image.initramfs.update import run as boot_update
from lim.image.security import boot_rights
from lim.image.security.tang.options import NO_TANG
from tests.unit.image.initramfs.boot_update_image import (
    build_image,
    make_options,
    mkinitcpio_image,
)
from tests.unit.image.initramfs.remote.fakes import (
    FULL_LISTING,
    rebuilds_images,
    running_root,
)

ROOT_LINE = "/dev/mapper/x / ext4 defaults 0 1\n"
OPEN_FSTAB = f"{ROOT_LINE}UUID=B00T  /boot/firmware  vfat  defaults  0  2\n"
CLOSED_FSTAB = f"{ROOT_LINE}UUID=B00T  /boot/firmware  vfat  defaults,fmask=0177,dmask=0077  0  2\n"
OPEN_CONF = "MODULES=most\nBUSYBOX=auto"
CLOSED_CONF = "MODULES=most\nBUSYBOX=auto\nUMASK=0077\n"
ADVICE = "every account on this system could read"


def _leave_open(root):
    (root / "etc/fstab").write_text(OPEN_FSTAB)
    (root / "etc/initramfs-tools/initramfs.conf").write_text(OPEN_CONF)
    image = root / "boot/initrd.img-6.6-v8"
    image.write_bytes(b"old initrd")
    image.chmod(0o644)
    return image


def _texts(root):
    paths = (root / "etc/fstab", root / "etc/initramfs-tools/initramfs.conf")
    return tuple(path.read_text() for path in paths)


def _mode(path):
    return path.stat().st_mode & 0o777


def _report(backend, session):
    boot_mount = Path(session.boot_bind_target())
    return files.report(backend, session.root_mount_path, boot_mount, make_options())


@pytest.fixture
def old_image(tmp_path):
    backend = InitramfsToolsBackend()
    session = build_image(tmp_path, backend)
    root = session.root_mount_path
    (root / "boot/firmware").mkdir()
    return backend, session, _leave_open(root)


@pytest.mark.usefixtures("home", "fake_runner")
class TestOfflineUpdate:
    def test_the_rights_are_closed_before_the_rebuild(self, old_image):
        backend, session, image = old_image
        rebuild, seen = backend.rebuild_initramfs, []

        def noting(target):
            seen.append((*_texts(target), _mode(image)))
            rebuild(target)

        backend.rebuild_initramfs = noting
        boot_update.update_image(make_options(), session, backend, NO_TANG)
        assert seen == [(CLOSED_FSTAB, CLOSED_CONF, 0o600)]
        assert _report(backend, session) is True

    def test_only_the_run_that_closes_them_advises_new_keys(self, old_image, capsys):
        backend, session, _image = old_image
        boot_update.update_image(make_options(), session, backend, NO_TANG)
        assert ADVICE in " ".join(capsys.readouterr().out.split())
        before = _texts(session.root_mount_path)
        boot_update.update_image(make_options(), session, backend, NO_TANG)
        assert ADVICE not in " ".join(capsys.readouterr().out.split())
        assert _texts(session.root_mount_path) == before

    def test_a_failed_rebuild_puts_the_old_state_back(self, old_image):
        backend, session, image = old_image

        def fail(_root):
            raise LimError("no space left")

        backend.rebuild_initramfs = fail
        with pytest.raises(LimError, match="no space left"):
            boot_update.update_image(make_options(), session, backend, NO_TANG)
        assert _texts(session.root_mount_path) == (OPEN_FSTAB, OPEN_CONF)
        assert _mode(image) == 0o644

    def test_an_image_on_the_boot_partition_keeps_its_mode(self, old_image):
        backend, session, image = old_image
        (session.root_mount_path / "boot/firmware").rmdir()
        boot_update.update_image(make_options(), session, backend, NO_TANG)
        assert _mode(image) == 0o644

    def test_arch_closes_the_boot_partition_and_names_its_options(self, tmp_path, capsys):
        backend, session = mkinitcpio_image(tmp_path)
        fstab = session.root_mount_path / "etc/fstab"
        fstab.write_text("UUID=B00T  /boot  vfat  defaults,umask=0022  0  0\n")
        assert _report(backend, session) is False
        boot_update.update_image(make_options(), session, backend, NO_TANG)
        out = " ".join(capsys.readouterr().out.split())
        assert "--rotate-host-keys --rotate-system-host-keys --rotate-onion" in out
        assert fstab.read_text() == "UUID=B00T  /boot  vfat  defaults,fmask=0177,dmask=0077  0  0\n"

    @pytest.mark.parametrize("name", ["etc/fstab", "etc/initramfs-tools/initramfs.conf"])
    def test_a_link_out_of_the_image_is_refused_and_not_written(self, old_image, tmp_path, name):
        backend, session, _image = old_image
        outside = tmp_path / "outside"
        outside.write_text(OPEN_FSTAB)
        linked = session.root_mount_path / name
        linked.unlink()
        linked.symlink_to(outside)
        with pytest.raises(LimError, match="Refusing to follow the symlink"):
            _report(backend, session)
        with pytest.raises(LimError, match="Refusing to follow the symlink"):
            boot_update.update_image(make_options(), session, backend, NO_TANG)
        assert outside.read_text() == OPEN_FSTAB

    def test_a_linked_boot_folder_is_refused_and_not_changed(self, old_image, tmp_path):
        backend, session, _image = old_image
        boot = session.root_mount_path / "boot"
        outside = boot.rename(tmp_path / "outside")
        boot.symlink_to(outside)
        with pytest.raises(LimError, match="Refusing to follow the symlink"):
            boot_rights.close(backend, session.root_mount_path, boot / "firmware")
        assert _mode(outside / "initrd.img-6.6-v8") == 0o644

    @pytest.mark.parametrize(
        "later",
        ["UMASK=0022", "  UMASK=0022", "\texport  UMASK=0022", "A=${B#x} UMASK=0", "unset UMASK"],
    )
    def test_a_later_setting_does_not_open_the_images_again(self, old_image, later):
        backend, session, _image = old_image
        conf = session.root_mount_path / "etc/initramfs-tools/initramfs.conf"
        conf.write_text(f"UMASK=0077\n{later}\n")
        boot_update.update_image(make_options(), session, backend, NO_TANG)
        assert conf.read_text() == f"UMASK=0077\n{later}\nUMASK=0077\n"

    @pytest.mark.parametrize(
        "options",
        [
            "fmask=0177",
            "umask=0022",
            "umask=0077,dmask=0022",
            "uid=1000,umask=0022",
            "uid=1000,umask=0077",
            "uid=pi,fmask=0177,dmask=0077",
            "users,umask=0077",
        ],
    )
    def test_a_half_closed_mount_is_closed(self, old_image, options):
        backend, session, _image = old_image
        fstab = session.root_mount_path / "etc/fstab"
        fstab.write_text(OPEN_FSTAB.replace("defaults  0  2", f"defaults,{options}  0  2"))
        boot_update.update_image(make_options(), session, backend, NO_TANG)
        assert fstab.read_text() == CLOSED_FSTAB

    @pytest.mark.parametrize(
        "line",
        [
            b"UUID=B00T /boot/firmware vfat defaults,umask=0077 0 2\n",
            b"UUID=B00T /boot/firmware vfat uid=0,umask=0077 0 2\n",
            b"UUID=B00T /boot/firmware vfat fmask=0177,dmask=0077 0 2\r\n",
            b"# gr\xfcn\nUUID=B00T /boot/firmware vfat umask=077 0 2",
        ],
    )
    def test_closed_files_stay_as_they_are_to_the_byte(self, old_image, capsys, line):
        backend, session, image = old_image
        root = session.root_mount_path
        conf = root / "etc/initramfs-tools/initramfs.conf"
        (root / "etc/fstab").write_bytes(line)
        conf.write_bytes(b"# \xfc\r\nUMASK=0077\r\n# UMASK=0022\nMY_UMASK=1\n")
        image.chmod(0o600)
        assert _report(backend, session) is True
        boot_update.update_image(make_options(), session, backend, NO_TANG)
        assert ADVICE not in " ".join(capsys.readouterr().out.split())
        assert (root / "etc/fstab").read_bytes() == line
        assert conf.read_bytes() == b"# \xfc\r\nUMASK=0077\r\n# UMASK=0022\nMY_UMASK=1\n"


class TestCheck:
    def test_open_rights_need_an_update_and_nothing_is_written(self, old_image, capsys):
        backend, session, image = old_image
        root = session.root_mount_path
        assert _report(backend, session) is False
        out = capsys.readouterr().out
        assert "changed  /etc/fstab" in out
        assert "changed  /etc/initramfs-tools/initramfs.conf" in out
        assert _texts(root) == (OPEN_FSTAB, OPEN_CONF)
        assert _mode(image) == 0o644

    def test_an_open_image_alone_needs_an_update(self, old_image, capsys, monkeypatch):
        monkeypatch.setattr(running, "_require_mounted_boot", lambda _root: None)
        backend, session, image = old_image
        root = session.root_mount_path
        (root / "boot/firmware/config.txt").touch()
        (root / "etc/fstab").write_text(CLOSED_FSTAB)
        (root / "etc/initramfs-tools/initramfs.conf").write_text(CLOSED_CONF)
        assert _report(backend, session) is False
        assert "changed  /boot/initrd.img-6.6-v8" in capsys.readouterr().out
        assert running.check_running_system(make_options(), root) is False
        assert _mode(image) == 0o644
        image.chmod(0o600)
        assert _report(backend, session) is True
        assert running.check_running_system(make_options(), root) is True

    def test_an_odd_image_name_never_reaches_the_terminal_raw(self, old_image, capsys):
        backend, session, image = old_image
        image.rename(image.with_name("initrd.img-\x1b[2K\nfake"))
        assert _report(backend, session) is False
        assert "initrd.img-\\x1b[2K\\nfake" in capsys.readouterr().out


class TestRunningSystem:
    def test_the_rights_are_closed_and_the_old_state_is_saved(
        self, tmp_path, fake_runner, monkeypatch
    ):
        _backend, root = running_root(tmp_path)
        rebuilds_images(monkeypatch)
        fake_runner.outputs["lsinitramfs"] = FULL_LISTING
        monkeypatch.setattr(running, "_require_mounted_boot", lambda _root: None)
        image = _leave_open(root)
        seen = []
        rebuild = InitramfsToolsBackend.rebuild_initramfs

        def noting(self, target):
            seen.append((*_texts(target), _mode(image)))
            rebuild(self, target)

        monkeypatch.setattr(InitramfsToolsBackend, "rebuild_initramfs", noting)
        assert running.check_running_system(make_options(), root) is False
        running.update_running_system(make_options(), root, tmp_path / "backups")
        assert seen == [(CLOSED_FSTAB, CLOSED_CONF, 0o600)]
        (saved,) = (tmp_path / "backups").iterdir()
        assert _texts(saved / "root") == (OPEN_FSTAB, OPEN_CONF)
