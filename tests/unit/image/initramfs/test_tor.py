import pytest

from lim.core.device import Device
from lim.core.errors import LimError
from lim.image.initramfs import get_backend, keygen, mkinitcpio
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.mkinitcpio import MkinitcpioBackend
from lim.image.plan import ImagePlan
from lim.image.security import encryption
from lim.image.security.tang.options import NO_TANG
from lim.image.session import ImageSession

MAPPER = "cryptroot"


@pytest.fixture
def plan():
    return ImagePlan(distribution="arch", raspberry_pi_version="4", tor_unlock=True)


@pytest.fixture
def debian_plan():
    return ImagePlan(distribution="raspios", root_filesystem="ext4", tor_unlock=True)


def _write_onion_hostname(root, address):
    onion_dir = root / keygen.ONION_STAGING_DIR
    onion_dir.mkdir(parents=True)
    (onion_dir / "hostname").write_text(f"{address}\n")


def _session(tmp_path):
    session = ImageSession(Device("mmcblk0"))
    session.root_partition_uuid = "ROOT-UUID"
    session.root_mapper_name = MAPPER
    session.root_mapper_path = f"/dev/mapper/{MAPPER}"
    session.boot_mount_path = tmp_path / "boot"
    session.boot_mount_path.mkdir()
    return session


class TestBackendDispatch:
    def test_arch_and_manjaro_use_mkinitcpio(self):
        assert isinstance(get_backend("arch"), MkinitcpioBackend)
        assert isinstance(get_backend("manjaro"), MkinitcpioBackend)

    def test_raspios_uses_initramfs_tools(self):
        assert isinstance(get_backend("raspios"), InitramfsToolsBackend)

    def test_unknown_distribution_raises(self):
        with pytest.raises(LimError, match="No initramfs backend"):
            get_backend("gentoo")


class TestMkinitcpioTorUnlock:
    def test_installs_hooks_and_returns_address(self, tmp_path, plan, fake_runner):
        onion = f"{'stableaddress':a<56}.onion"
        _write_onion_hostname(tmp_path, onion)

        address = MkinitcpioBackend().install_tor_unlock(plan.distribution, tmp_path)

        assert address == onion
        assert len(fake_runner.find("chroot", "pacman", "--needed", "tor", "busybox")) == 1
        assert len(fake_runner.find("install", "install", "etc/initcpio/install/tor")) == 1
        assert len(fake_runner.find("install", "hook", "etc/initcpio/hooks/tor")) == 1
        assert len(fake_runner.find("install", "torrc", "etc/tor/initramfs-torrc")) == 1
        assert fake_runner.find("chroot", "/bin/bash", "-s") == []

    def test_generates_keys_when_missing(self, tmp_path, plan, fake_runner):
        with pytest.raises(LimError, match="produced no"):
            MkinitcpioBackend().install_tor_unlock(plan.distribution, tmp_path)
        keygen_calls = fake_runner.find("chroot", "/bin/bash", "-s", "--")
        assert [call[-1] for call in keygen_calls] == [f"/{keygen.ONION_STAGING_DIR}"]


class TestMkinitcpioBootloader:
    def test_cmdline_txt_gets_network_params(self, tmp_path, plan):
        root = tmp_path / "root"
        (root / "etc").mkdir(parents=True)
        (root / "etc" / "hostname").write_text("myhost\n")
        session = _session(tmp_path)
        (session.boot_mount_path / "cmdline.txt").write_text("root=/dev/mmcblk0p2 rw rootwait\n")

        MkinitcpioBackend().configure_bootloader(plan, session, root)

        content = (session.boot_mount_path / "cmdline.txt").read_text()
        assert "ip=::::myhost:eth0:dhcp" in content
        assert "net.ifnames=0" in content
        assert "cryptdevice=UUID=ROOT-UUID:cryptroot" in content
        assert "root=/dev/mmcblk0p2" not in content


class TestMkinitcpioHooksLine:
    def _mkinitcpio_conf(self, root):
        path = root / "etc/mkinitcpio.conf"
        path.parent.mkdir(parents=True)
        path.write_text(
            "MODULES=()\n"
            "BINARIES=()\n"
            f"HOOKS=({mkinitcpio.MKINITCPIO_HOOKS_PREFIX} "
            f"{mkinitcpio.MKINITCPIO_HOOKS_SUFFIX})\n"
        )
        return path

    @pytest.mark.usefixtures("fake_runner")
    def test_tor_hook_between_netconf_and_dropbear(self, tmp_path, plan):
        path = self._mkinitcpio_conf(tmp_path)
        MkinitcpioBackend().configure_initramfs(plan, tmp_path)
        assert "netconf tor dropbear encryptssh" in path.read_text()

    @pytest.mark.usefixtures("fake_runner")
    def test_no_tor_hook_when_disabled(self, tmp_path, plan):
        plan.tor_unlock = False
        path = self._mkinitcpio_conf(tmp_path)
        MkinitcpioBackend().configure_initramfs(plan, tmp_path)
        content = path.read_text()
        assert "netconf dropbear encryptssh" in content
        assert " tor " not in content


class TestInitramfsToolsBackend:
    def test_crypttab_uses_initramfs_option(self, tmp_path, debian_plan):
        root = tmp_path / "root"
        (root / "etc").mkdir(parents=True)
        session = _session(tmp_path)
        InitramfsToolsBackend().register_encrypted_root(debian_plan, session, root)
        crypttab = (root / "etc/crypttab").read_text()
        assert "cryptroot UUID=ROOT-UUID none luks,initramfs" in crypttab
        assert "/dev/mapper/cryptroot" in (root / "etc/fstab").read_text()

    def test_cmdline_points_at_mapper_with_network(self, tmp_path, debian_plan):
        root = tmp_path / "root"
        (root / "etc").mkdir(parents=True)
        (root / "etc" / "hostname").write_text("pi\n")
        session = _session(tmp_path)
        (session.boot_mount_path / "cmdline.txt").write_text(
            "console=serial0,115200 root=PARTUUID=abcd-02 rootfstype=ext4 rootwait\n"
        )
        (session.boot_mount_path / "config.txt").write_text("dtparam=audio=on\n")

        InitramfsToolsBackend().configure_bootloader(debian_plan, session, root)

        cmdline = (session.boot_mount_path / "cmdline.txt").read_text()
        assert "root=/dev/mapper/cryptroot" in cmdline
        assert "root=PARTUUID=abcd-02" not in cmdline
        assert "ip=::::pi:eth0:dhcp" in cmdline
        assert "tor_ntp=" in cmdline
        assert cmdline.count("\n") == 1
        assert "auto_initramfs=1" in (session.boot_mount_path / "config.txt").read_text()

    def test_install_tor_unlock_places_initramfs_tools_scripts(
        self, tmp_path, debian_plan, fake_runner, capsys
    ):
        onion = f"{'debianonion':a<56}.onion"
        _write_onion_hostname(tmp_path, onion)
        address = InitramfsToolsBackend().install_tor_unlock(debian_plan.distribution, tmp_path)
        assert address == onion
        assert f"torsocks ssh -t root@{onion} cryptroot-unlock" in capsys.readouterr().out
        assert len(fake_runner.find("install", "hook", "hooks/tor")) == 1
        assert len(fake_runner.find("premount", "init-premount/tor")) == 1
        assert len(fake_runner.find("bottom", "init-bottom/tor")) == 1
        assert len(fake_runner.find("chroot", "apt-get", "install", "tor", "busybox")) == 1

    def test_initramfs_is_generated_root_only(self, tmp_path, debian_plan, fake_runner):
        conf = tmp_path / "etc/initramfs-tools/initramfs.conf"
        conf.parent.mkdir(parents=True)
        conf.write_text("MODULES=most\nUMASK=0022\n")

        backend = InitramfsToolsBackend()
        backend.configure_initramfs(debian_plan, tmp_path)
        backend.create_initramfs(tmp_path)

        assert conf.read_text().splitlines()[-1] == "UMASK=0077"
        assert len(fake_runner.find("chroot", "update-initramfs", "-c", "-k", "all")) == 1
        assert fake_runner.find("chroot", "update-initramfs", "-u") == []

    def test_initramfs_is_updated_when_creating_fails(self, tmp_path, fake_runner):
        fake_runner.failures.add("update-initramfs -c")

        InitramfsToolsBackend().create_initramfs(tmp_path)

        assert len(fake_runner.find("chroot", "update-initramfs", "-u", "-k", "all")) == 1


class TestBootPartitionMount:
    def _encrypt(self, monkeypatch, tmp_path, plan, fstab_text):
        root = tmp_path / "root"
        (root / "etc").mkdir(parents=True)
        (root / "etc/fstab").write_text(fstab_text)
        session = _session(tmp_path)
        session.root_mount_path = root
        backend = get_backend(plan.distribution)
        for step in (
            "install_authorized_key",
            "configure_initramfs",
            "create_initramfs",
            "configure_bootloader",
        ):
            monkeypatch.setattr(backend, step, lambda *_args: None)
        monkeypatch.setattr(backend, "install_tor_unlock", lambda *_args: "x.onion")
        monkeypatch.setattr(encryption, "get_backend", lambda _distribution: backend)
        monkeypatch.setattr(encryption.guard, "require_unlock_entries", lambda *_args, **_tor: None)
        encryption.configure_encryption(plan, session, tmp_path / "authorized_keys", NO_TANG)
        return (root / "etc/fstab").read_text().splitlines()

    @pytest.mark.usefixtures("fake_runner")
    def test_raspios_firmware_mount_is_root_only(self, monkeypatch, tmp_path, debian_plan):
        lines = self._encrypt(
            monkeypatch,
            tmp_path,
            debian_plan,
            "proc  /proc  proc  defaults  0  0\n"
            "PARTUUID=abcd-01  /boot/firmware  vfat  defaults,umask=0022  0  2\n",
        )
        assert "PARTUUID=abcd-01  /boot/firmware  vfat  defaults,fmask=0177,dmask=0077  0  2" in (
            lines
        )
        assert "proc  /proc  proc  defaults  0  0" in lines

    @pytest.mark.usefixtures("fake_runner")
    def test_arch_boot_mount_is_root_only(self, monkeypatch, tmp_path, plan):
        lines = self._encrypt(
            monkeypatch,
            tmp_path,
            plan,
            "# <file system> <dir> <type> <options> <dump> <pass>\n"
            "UUID=B00T  /boot  vfat  defaults  0  0\n",
        )
        assert "UUID=B00T  /boot  vfat  defaults,fmask=0177,dmask=0077  0  0" in lines
        assert "# <file system> <dir> <type> <options> <dump> <pass>" in lines

    def test_restriction_is_idempotent(self, tmp_path):
        fstab = tmp_path / "fstab"
        fstab.write_text("UUID=B00T  /boot  vfat  defaults,fmask=0177,dmask=0077  0  0\n")
        encryption.restrict_boot_mount(fstab)
        assert fstab.read_text() == (
            "UUID=B00T  /boot  vfat  defaults,fmask=0177,dmask=0077  0  0\n"
        )

    def test_non_vfat_and_lookalike_mounts_are_untouched(self, tmp_path):
        fstab = tmp_path / "fstab"
        original = (
            "/dev/sda3  /bootstrap  vfat  defaults  0  0\n/dev/sda1  /boot  ext4  defaults  0  2\n"
        )
        fstab.write_text(original)
        encryption.restrict_boot_mount(fstab)
        assert fstab.read_text() == original
