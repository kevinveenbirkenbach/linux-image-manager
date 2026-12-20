import pytest

from lim.core.errors import LimError
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.initramfs.update import guard, running
from tests.unit.image.initramfs.boot_update_image import (
    digest,
    make_options,
    new_key_file,
)
from tests.unit.image.initramfs.remote.fakes import (
    FULL_LISTING,
    rebuilds_images,
    running_root,
)


class TestMissingEntries:
    def test_full_listing_misses_nothing(self):
        assert guard.missing_entries(FULL_LISTING, tor=True) == []

    def test_listing_without_dropbear_misses_it(self):
        listing = FULL_LISTING.replace("usr/sbin/dropbear\n", "")
        assert guard.missing_entries(listing, tor=False) == ["dropbear"]

    def test_tor_entries_are_required_only_with_tor(self):
        listing = "usr/sbin/dropbear\nroot-Ab12/.ssh/authorized_keys\n"
        assert guard.missing_entries(listing, tor=False) == []
        assert guard.missing_entries(listing, tor=True) == ["tor", "onion key"]

    def test_similar_names_do_not_count(self):
        listing = (
            "usr/sbin/dropbearkey\nroot/authorized_keys\nusr/bin/torsocks\n"
            "etc/initramfs-tools/hooks/tor\netc/tor/onion/hs_ed25519_public_key\n"
        )
        assert guard.missing_entries(listing, tor=True) == [
            "dropbear",
            "authorized_keys",
            "tor",
            "onion key",
        ]


class TestImages:
    def test_mkinitcpio_images_are_listed_with_lsinitcpio(self, tmp_path, fake_runner):
        (tmp_path / "boot").mkdir()
        (tmp_path / "boot/initramfs-linux.img").write_bytes(b"img")
        fake_runner.outputs["lsinitcpio"] = FULL_LISTING
        guard.require_unlock_entries(MkinitcpioBackend(), tmp_path, tmp_path / "boot", tor=True)
        assert fake_runner.find("lsinitcpio", str(tmp_path / "boot/initramfs-linux.img"))

    def test_every_debian_image_is_checked(self, tmp_path, fake_runner):
        backend, root = running_root(tmp_path)
        fake_runner.outputs["lsinitramfs"] = FULL_LISTING
        guard.require_unlock_entries(backend, root, root / "boot/firmware", tor=True)
        listed = [command[-1] for command in fake_runner.find("lsinitramfs")]
        assert listed == [
            str(root / "boot/firmware/initramfs8"),
            str(root / "boot/initrd.img-6.6-v8"),
        ]

    def test_retained_backup_images_are_not_checked(self, tmp_path, fake_runner):
        backend, root = running_root(tmp_path)
        (root / "boot/initrd.img-6.6-v8.bak").write_bytes(b"booted initrd")
        (root / "boot/initrd.img-6.6-v8.old-dkms").write_bytes(b"dkms initrd")
        fake_runner.outputs[".bak"] = "usr/sbin/dropbear\n"
        fake_runner.outputs[".old-dkms"] = "usr/sbin/dropbear\n"
        fake_runner.outputs["lsinitramfs"] = FULL_LISTING
        guard.require_unlock_entries(backend, root, root / "boot/firmware", tor=True)

    def test_no_image_is_a_failure(self, tmp_path, fake_runner):
        (tmp_path / "boot").mkdir()
        with pytest.raises(LimError, match="No rebuilt initramfs"):
            guard.require_unlock_entries(
                InitramfsToolsBackend(), tmp_path, tmp_path / "boot", tor=False
            )


class TestLockOutRestore:
    @pytest.fixture
    def rebuilt(self, tmp_path, fake_runner, monkeypatch):
        _backend, root = running_root(tmp_path)
        rebuilds_images(monkeypatch)
        return root

    @pytest.mark.parametrize("dropped", ["usr/sbin/dropbear\n", "usr/bin/tor\n"])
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

    def test_full_listing_keeps_the_new_initramfs(self, rebuilt, tmp_path, fake_runner):
        fake_runner.outputs["lsinitramfs"] = FULL_LISTING
        running.update_running_system(make_options(), rebuilt, tmp_path / "backups")
        assert (rebuilt / "boot/firmware/initramfs8").read_bytes() == b"new initramfs"
