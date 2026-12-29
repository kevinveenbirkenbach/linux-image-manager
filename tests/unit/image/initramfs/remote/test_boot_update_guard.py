import os
import shutil
from pathlib import Path

import pytest

from lim.core.errors import LimError
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.initramfs.update import backup, guard, running
from lim.image.security.tang import boot_files, hashes
from tests.unit.image.initramfs._boot_update_image import (
    digest,
    make_options,
    new_key_file,
)
from tests.unit.image.initramfs.remote._fakes import (
    FULL_LISTING,
    ROOT_ENTRY,
    rebuilds_images,
    running_root,
)

ROOT_ENTRIES = InitramfsToolsBackend().root_entries()


class TestMissingEntries:
    def test_full_listing_misses_nothing(self):
        assert guard.missing_entries(FULL_LISTING, ROOT_ENTRIES, tor=True) == []

    def test_listing_without_dropbear_misses_it(self):
        listing = FULL_LISTING.replace("usr/sbin/dropbear\n", "")
        assert guard.missing_entries(listing, {}, tor=False) == ["dropbear"]

    def test_tor_entries_are_required_only_with_tor(self):
        listing = "usr/sbin/dropbear\nroot-Ab12/.ssh/authorized_keys\n"
        assert guard.missing_entries(listing, {}, tor=False) == []
        assert guard.missing_entries(listing, {}, tor=True) == ["tor", "onion key"]

    def test_a_long_listing_counts_like_a_short_one(self):
        rights = "-rwxr-xr-x   1 root     root       275304 Jan  1  1970 "
        names = FULL_LISTING.replace(ROOT_ENTRY, "cryptroot/crypttab").splitlines()
        listing = "".join(f"{rights}{name}\n" for name in names)
        assert guard.missing_entries(listing, ROOT_ENTRIES, tor=True) == []

    @pytest.mark.parametrize(
        "entry",
        [
            "",
            ROOT_ENTRY.replace(" 66 ", "  0 "),
            ROOT_ENTRY.replace("crypttab", "crypttab.old"),
            ROOT_ENTRY.replace("-rw-r--r--", "drwxr-xr-x"),
        ],
        ids=["missing", "empty", "another name", "a folder"],
    )
    def test_an_image_that_does_not_know_its_encrypted_root_is_refused(self, entry):
        listing = FULL_LISTING.replace(ROOT_ENTRY, entry)
        missing = guard.missing_entries(listing, ROOT_ENTRIES, tor=True)
        assert missing == list(ROOT_ENTRIES)

    def test_similar_names_do_not_count(self):
        listing = (
            "usr/sbin/dropbearkey\nroot/authorized_keys\nusr/bin/torsocks\n"
            "etc/initramfs-tools/hooks/tor\netc/tor/onion/hs_ed25519_public_key\n"
        )
        assert guard.missing_entries(listing, {}, tor=True) == [
            "dropbear",
            "authorized_keys",
            "tor",
            "onion key",
        ]


class TestImages:
    def test_mkinitcpio_images_are_listed_with_lsinitcpio(self, tmp_path, fake_runner):
        (tmp_path / "boot").mkdir()
        (tmp_path / "boot/initramfs-linux.img").write_bytes(b"img")
        fake_runner.outputs["lsinitcpio"] = FULL_LISTING.replace(ROOT_ENTRY, "")
        guard.require_unlock_entries(
            MkinitcpioBackend(), tmp_path, tmp_path / "boot", tor=True, as_before=guard.ALL_NEW
        )
        assert fake_runner.find("chroot", str(tmp_path), "lsinitcpio /boot/initramfs-linux.img")

    def test_every_debian_image_is_checked(self, tmp_path, fake_runner):
        backend, root = running_root(tmp_path)
        fake_runner.outputs["lsinitramfs"] = FULL_LISTING
        guard.require_unlock_entries(
            backend, root, root / "boot/firmware", tor=True, as_before=guard.ALL_NEW
        )
        listed = [command[-1] for command in fake_runner.find("lsinitramfs")]
        assert listed == ["/boot/firmware/initramfs8", "/boot/initrd.img-6.6-v8"]

    def test_retained_backup_images_are_not_checked(self, tmp_path, fake_runner):
        backend, root = running_root(tmp_path)
        (root / "boot/initrd.img-6.6-v8.bak").write_bytes(b"booted initrd")
        (root / "boot/initrd.img-6.6-v8.old-dkms").write_bytes(b"dkms initrd")
        fake_runner.outputs[".bak"] = "usr/sbin/dropbear\n"
        fake_runner.outputs[".old-dkms"] = "usr/sbin/dropbear\n"
        fake_runner.outputs["lsinitramfs"] = FULL_LISTING
        guard.require_unlock_entries(
            backend, root, root / "boot/firmware", tor=True, as_before=guard.ALL_NEW
        )

    @pytest.mark.usefixtures("fake_runner")
    def test_no_image_is_a_failure(self, tmp_path):
        (tmp_path / "boot").mkdir()
        with pytest.raises(LimError, match="No rebuilt initramfs"):
            guard.require_unlock_entries(
                InitramfsToolsBackend(),
                tmp_path,
                tmp_path / "boot",
                tor=False,
                as_before=guard.ALL_NEW,
            )


class TestRebuild:
    @pytest.fixture
    def rebuild(self, tmp_path, monkeypatch):
        backend, boot = InitramfsToolsBackend(), tmp_path / "boot"
        (boot / "firmware").mkdir(parents=True)
        image = boot / "initrd.img-6.6"
        image.write_bytes(b"old initrd")
        os.utime(image, ns=(1, 1))

        def run(write, partition, accepted):
            monkeypatch.setattr(backend, "rebuild_initramfs", lambda _root: write(image))
            now = hashes.hash_boot_dir(boot) | hashes.hash_boot_dir(boot / partition)
            entries = tuple({"path": name, "old": None, "new": now[name]} for name in accepted)
            refresh = boot_files.Refresh((), entries, ())
            guard.rebuild(backend, tmp_path, boot / partition, refresh, changes_unlock=False)

        return run

    def test_a_rewritten_image_passes(self, rebuild):
        rebuild(os.utime, partition=".", accepted=())

    def test_an_image_that_only_the_encrypted_root_holds_is_refused(self, rebuild):
        with pytest.raises(LimError, match="No initramfs lies on the boot partition"):
            rebuild(os.utime, partition="firmware", accepted=())

    def test_an_untouched_image_is_refused(self, rebuild):
        with pytest.raises(LimError, match=r"initrd\.img-6\.6 untouched"):
            rebuild(lambda _image: None, partition=".", accepted=())

    def test_an_odd_image_name_never_reaches_the_terminal_raw(self, rebuild, tmp_path):
        (tmp_path / "boot/initrd.img-\x1b[2K").write_bytes(b"foreign")
        with pytest.raises(LimError, match=r"initrd\.img-\\x1b\[2K") as excinfo:
            rebuild(os.utime, partition=".", accepted=())
        assert str(excinfo.value).isprintable()

    @pytest.mark.parametrize(("write", "named"), [(lambda _image: None, True), (os.utime, False)])
    def test_an_accepted_image_may_stay_and_lim_names_it(self, rebuild, capsys, write, named):
        rebuild(write, partition=".", accepted=("initrd.img-6.6",))
        assert ("initrd.img-6.6" in capsys.readouterr().out) is named

    def test_an_accepted_image_with_an_odd_name_may_stay(self, rebuild, tmp_path, capsys):
        (tmp_path / "boot/initrd.img-\u200b").write_bytes(b"the operator keeps it")
        rebuild(os.utime, partition=".", accepted=(r"initrd.img-\u200b",))
        assert r"initrd.img-\u200b stays as it was" in capsys.readouterr().out

    def test_an_accepted_name_covers_only_the_file_on_the_boot_partition(self, rebuild):
        with pytest.raises(LimError, match=r"boot/initrd\.img-6\.6 untouched"):
            rebuild(lambda _image: None, partition="firmware", accepted=("initrd.img-6.6",))


SYSTEM_KEY_PATH = "etc/ssh/ssh_host_ecdsa_key"


@pytest.fixture
def usual_umask():
    before = os.umask(0o022)
    yield
    os.umask(before)


@pytest.mark.usefixtures("usual_umask")
@pytest.mark.parametrize(
    "relative", [SYSTEM_KEY_PATH, "etc/dropbear/initramfs/dropbear_ecdsa_host_key"]
)
def test_a_restored_private_key_is_never_readable_for_others(tmp_path, monkeypatch, relative):
    _backend, root = running_root(tmp_path)
    target = running.RunningSystem(root, running.boot_dir(root))
    key = root / relative
    key.write_text("private")
    key.chmod(0o600)
    saved = backup.create(tmp_path / "backups", target, (SYSTEM_KEY_PATH,))
    key.unlink()
    modes = []
    copystat = shutil.copystat

    def watched(source, copy, **options):
        if Path(copy) == key:
            modes.append(key.stat().st_mode & 0o777)
        copystat(source, copy, **options)

    monkeypatch.setattr(shutil, "copystat", watched)
    backup.restore(saved, target, (SYSTEM_KEY_PATH,))
    assert modes == [0o600]
    assert key.read_text() == "private"


class TestLockOutRestore:
    @pytest.fixture
    def rebuilt(self, tmp_path, monkeypatch):
        _backend, root = running_root(tmp_path)
        rebuilds_images(monkeypatch)
        return root

    @pytest.mark.parametrize("dropped", ["usr/sbin/dropbear\n", "usr/bin/tor\n", ROOT_ENTRY])
    def test_missing_entry_restores_the_backup_and_fails(
        self, rebuilt, tmp_path, fake_runner, dropped
    ):
        keys = InitramfsToolsBackend().authorized_keys_path(rebuilt)
        before = digest(keys)
        fake_runner.outputs["lsinitramfs"] = FULL_LISTING.replace(dropped, "")
        options = make_options(authorized_keys=(new_key_file(tmp_path),))
        with pytest.raises(LimError, match="restored the backup"):
            running.update_running_system(options, rebuilt, tmp_path / "backups")
        assert digest(keys) == before
        assert (rebuilt / "boot/firmware/initramfs8").read_bytes() == b"old initramfs"

    def test_a_boot_partition_must_be_mounted_before_anything_changes(
        self, rebuilt, tmp_path, fake_runner, monkeypatch
    ):
        fake_runner.outputs["lsinitramfs"] = FULL_LISTING
        boot = rebuilt / "boot/firmware"
        (rebuilt / "etc/fstab").write_text(
            "UUID=1 /boot/firmware/ auto nofail 0 2\nUUID=2 /boot/efi vfat noauto 0 2\n"
        )
        with pytest.raises(LimError, match="nothing is mounted there"):
            running.update_running_system(make_options(), rebuilt, tmp_path / "backups")
        with pytest.raises(LimError, match="nothing is mounted there"):
            running.check_running_system(make_options(check=True), rebuilt)
        assert (boot / "initramfs8").read_bytes() == b"old initramfs"
        assert not (tmp_path / "backups").exists()
        monkeypatch.setattr(Path, "is_mount", lambda path: path == boot)
        running.update_running_system(make_options(), rebuilt, tmp_path / "backups")
        assert (boot / "initramfs8").read_bytes() == b"new initramfs"

    def test_full_listing_keeps_the_new_initramfs(self, rebuilt, tmp_path, fake_runner):
        fake_runner.outputs["lsinitramfs"] = FULL_LISTING
        running.update_running_system(make_options(), rebuilt, tmp_path / "backups")
        assert (rebuilt / "boot/firmware/initramfs8").read_bytes() == b"new initramfs"
