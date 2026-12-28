import pytest

from lim.core.errors import LimError
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.update import run as boot_update
from lim.image.initramfs.update import running
from lim.image.security import boot_rights
from lim.image.security.tang.options import NO_TANG
from tests.unit.image.initramfs._boot_update_image import make_options, mkinitcpio_image
from tests.unit.image.initramfs.files._open_image import (
    CLOSED_CONF,
    CLOSED_FSTAB,
    CONF,
    FSTAB,
    ONION_KEY,
    OPEN_CONF,
    OPEN_FSTAB,
    advised,
    leave_open,
    mode,
    report,
    texts,
)
from tests.unit.image.initramfs.remote._fakes import (
    FULL_LISTING,
    rebuilds_images,
    running_root,
)


@pytest.mark.usefixtures("home", "fake_runner")
class TestOfflineUpdate:
    def test_the_rights_are_closed_before_the_rebuild(self, old_image):
        backend, session, image = old_image
        rebuild, seen = backend.rebuild_initramfs, []

        def noting(target):
            seen.append((*texts(target), mode(image)))
            rebuild(target)

        backend.rebuild_initramfs = noting
        boot_update.update_image(make_options(), session, backend, NO_TANG)
        assert seen == [(CLOSED_FSTAB, CLOSED_CONF, 0o600)]
        assert report(backend, session) is True

    def test_a_second_run_changes_nothing(self, old_image):
        backend, session, _image = old_image
        for _ in range(2):
            boot_update.update_image(make_options(), session, backend, NO_TANG)
            assert texts(session.root_mount_path) == (CLOSED_FSTAB, CLOSED_CONF)

    def test_a_failed_rebuild_puts_the_old_state_back(self, old_image):
        backend, session, image = old_image

        def fail(_root):
            raise LimError("no space left")

        backend.rebuild_initramfs = fail
        with pytest.raises(LimError, match="no space left"):
            boot_update.update_image(make_options(), session, backend, NO_TANG)
        assert texts(session.root_mount_path) == (OPEN_FSTAB, OPEN_CONF)
        assert mode(image) == 0o644

    def test_an_image_on_the_boot_partition_keeps_its_mode(self, old_image):
        backend, session, image = old_image
        (session.root_mount_path / "boot/firmware").rmdir()
        boot_update.update_image(make_options(), session, backend, NO_TANG)
        assert mode(image) == 0o644

    def test_arch_closes_the_boot_partition_and_names_its_options(self, tmp_path, capsys):
        backend, session = mkinitcpio_image(tmp_path)
        fstab = session.root_mount_path / "etc/fstab"
        fstab.write_text("UUID=B00T  /boot  vfat  defaults,umask=0022  0  0\n")
        for key in ("etc/ssh/ssh_host_ecdsa_key", ONION_KEY):
            (session.root_mount_path / key).write_bytes(b"old key")
        assert report(backend, session) is False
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
            report(backend, session)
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
        assert mode(outside / "initrd.img-6.6-v8") == 0o644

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
            "owner,umask=0022",
            "group,users,umask=0077",
        ],
    )
    def test_a_half_closed_mount_is_closed(self, old_image, options):
        backend, session, _image = old_image
        fstab = session.root_mount_path / "etc/fstab"
        fstab.write_text(OPEN_FSTAB.replace("defaults  0  2", f"defaults,{options}  0  2"))
        boot_update.update_image(make_options(), session, backend, NO_TANG)
        assert fstab.read_text() == CLOSED_FSTAB

    @pytest.mark.parametrize("option", ["owner", "group"])
    def test_the_owner_of_the_device_may_not_mount_it_and_no_new_keys_are_advised(
        self, old_image, capsys, option
    ):
        backend, session, image = old_image
        fstab, conf = (session.root_mount_path / name for name in (FSTAB, CONF))
        fstab.write_text(CLOSED_FSTAB.replace("defaults,fmask", f"defaults,{option},fmask"))
        conf.write_text(CLOSED_CONF)
        image.chmod(0o600)
        assert report(backend, session) is False
        boot_update.update_image(make_options(), session, backend, NO_TANG)
        assert fstab.read_text() == CLOSED_FSTAB
        assert not advised(capsys)
        assert report(backend, session) is True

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
        assert report(backend, session) is True
        boot_update.update_image(make_options(), session, backend, NO_TANG)
        assert not advised(capsys)
        assert (root / "etc/fstab").read_bytes() == line
        assert conf.read_bytes() == b"# \xfc\r\nUMASK=0077\r\n# UMASK=0022\nMY_UMASK=1\n"


class TestCheck:
    def test_open_rights_need_an_update_and_nothing_is_written(self, old_image, capsys):
        backend, session, image = old_image
        root = session.root_mount_path
        assert report(backend, session) is False
        out = capsys.readouterr().out
        assert "changed  /etc/fstab" in out
        assert "changed  /etc/initramfs-tools/initramfs.conf" in out
        assert texts(root) == (OPEN_FSTAB, OPEN_CONF)
        assert mode(image) == 0o644

    def test_an_open_image_alone_needs_an_update(self, old_image, capsys, monkeypatch):
        monkeypatch.setattr(running, "_require_mounted_boot", lambda _root: None)
        backend, session, image = old_image
        root = session.root_mount_path
        (root / "boot/firmware/config.txt").touch()
        (root / "etc/fstab").write_text(CLOSED_FSTAB)
        (root / "etc/initramfs-tools/initramfs.conf").write_text(CLOSED_CONF)
        assert report(backend, session) is False
        assert "changed  /boot/initrd.img-6.6-v8" in capsys.readouterr().out
        assert running.check_running_system(make_options(), root) is False
        assert mode(image) == 0o644
        image.chmod(0o600)
        assert report(backend, session) is True
        assert running.check_running_system(make_options(), root) is True

    def test_an_odd_image_name_never_reaches_the_terminal_raw(self, old_image, capsys):
        backend, session, image = old_image
        image.rename(image.with_name("initrd.img-\x1b[2K\nfake"))
        assert report(backend, session) is False
        assert "initrd.img-\\x1b[2K\\nfake" in capsys.readouterr().out


class TestRunningSystem:
    def test_the_rights_are_closed_and_the_old_state_is_saved(
        self, tmp_path, fake_runner, monkeypatch
    ):
        _backend, root = running_root(tmp_path)
        rebuilds_images(monkeypatch)
        fake_runner.outputs["lsinitramfs"] = FULL_LISTING
        monkeypatch.setattr(running, "_require_mounted_boot", lambda _root: None)
        image = leave_open(root)
        seen = []
        rebuild = InitramfsToolsBackend.rebuild_initramfs

        def noting(self, target):
            seen.append((*texts(target), mode(image)))
            rebuild(self, target)

        monkeypatch.setattr(InitramfsToolsBackend, "rebuild_initramfs", noting)
        assert running.check_running_system(make_options(), root) is False
        running.update_running_system(make_options(), root, tmp_path / "backups")
        assert seen == [(CLOSED_FSTAB, CLOSED_CONF, 0o600)]
        (saved,) = (tmp_path / "backups").iterdir()
        assert texts(saved / "root") == (OPEN_FSTAB, OPEN_CONF)
