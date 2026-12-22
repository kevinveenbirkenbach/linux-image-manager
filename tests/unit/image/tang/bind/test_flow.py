from dataclasses import replace
from functools import partial

import pytest

from lim.core import system
from lim.core.errors import LimError
from lim.image import setup
from lim.image.initramfs import get_backend
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.update import run as boot_update
from lim.image.plan import ImagePlan
from lim.image.security import encryption
from lim.image.security.tamper import settings as tamper_settings
from lim.image.security.tang import binding, clevis, flow, hashes
from lim.image.security.tang.options import NO_TANG, TangOptions
from tests.unit.image.initramfs.boot_update_image import build_image, make_options

UNLOCK_TARGET = "etc/lim/tang/unlock-target"


@pytest.fixture
def tang(write_config, adv_file, wireguard_config):
    def options(data):
        return TangOptions(
            url="http://10.8.0.1:7500",
            transport=data["transport"],
            transport_config=write_config(data, 0o600),
            adv=adv_file,
            relay_url="http://192.168.7.9:7500",
            remove=False,
        )

    options.wireguard = options(wireguard_config)
    return options


@pytest.fixture
def steps(monkeypatch):
    seen = []
    monkeypatch.setattr(flow, "stage", lambda *_args: seen.append("bind"))
    monkeypatch.setattr(flow, "stage_removal", lambda *_args: seen.append("remove"))
    monkeypatch.setattr(binding, "report_duplicates", lambda _device: seen.append("report"))
    return seen


def _where(tmp_path):
    return flow.Target(tmp_path / "root", "/dev/sda2", "uuid-a", "rootmap")


def _record(order, name, *_args):
    order.append(name)


@pytest.fixture
def bind_run(request, tmp_path, monkeypatch, tang):
    request.getfixturevalue("local_install")
    installed, bound = [], []

    def install(*args):
        installed.append(args)

    def add(root, device, wanted):
        bound.append((root, device, wanted))
        return 3, binding.Pending(root, device, [], [])

    monkeypatch.setattr(flow, "install_packages", install)
    monkeypatch.setattr(binding, "add", add)

    def run(config):
        where = _where(tmp_path)
        (where.root / "etc").mkdir(parents=True, exist_ok=True)
        (where.root / "etc/fstab").write_text("/dev/mmcblk0p1 /boot/firmware vfat defaults 0 2\n")
        flow.bind(InitramfsToolsBackend(), where, tang(request.getfixturevalue(config)))
        return where, installed, bound

    return run


class TestBind:
    @pytest.mark.parametrize(
        "case", [("wireguard_config", "wireguard-tools"), ("tor_config", "tor")]
    )
    def test_installs_clevis_stages_the_transport_and_the_bound_slot(self, bind_run, case):
        config, transport_package = case
        where, installed, bound = bind_run(config)
        family, root, names = installed[0]
        assert (family, root) == ("raspios", where.root)
        assert {"clevis", "clevis-initramfs", "iproute2", transport_package} <= set(names.split())
        assert [args[:2] for args in bound] == [(where.root, "/dev/sda2")]
        assert (where.root / UNLOCK_TARGET).read_text() == "uuid-a 3 rootmap\n"
        assert (where.root / "etc/initramfs-tools/scripts/init-premount/lim-tang-unlock").is_file()
        assert (where.root / "etc/lim/tang/unlock.sh").is_file()
        assert tamper_settings.load(where.root).package_manager == "apt"
        assert (where.root / "etc/apt/apt.conf.d/80lim-tamper").is_file()


class TestForgetAndRemove:
    def test_the_transport_config_is_deleted_after_a_bind(self, tang):
        flow.forget(tang.wireguard)
        assert not tang.wireguard.transport_config.exists()

    @pytest.mark.parametrize(("finish", "kept"), [("commit", False), ("abort", True)])
    def test_removal_parks_the_staged_target_until_it_finishes(
        self, tmp_path, monkeypatch, finish, kept
    ):
        where = _where(tmp_path)
        target = where.root / UNLOCK_TARGET
        target.parent.mkdir(parents=True)
        target.write_text("uuid-a 3 rootmap\n")
        monkeypatch.setattr(binding, "removal", lambda *args: binding.Pending(*args, [], []))
        staged = []
        flow.stage_removal(where, staged)
        assert not target.exists()
        for item in staged:
            getattr(item, finish)()
        assert target.exists() is kept
        assert [path.name for path in target.parent.iterdir()] == (["unlock-target"] * kept)

    def test_a_failed_parked_delete_names_only_the_parked_path(self, tmp_path, monkeypatch):
        monkeypatch.setattr(binding, "unbind", lambda *_args: None)
        parked = tmp_path / "unlock-target.removed"
        parked.mkdir()
        slot = clevis.Binding(9876, frozenset(), frozenset())
        staged = [binding.Pending(tmp_path, "d", [], [slot]), flow.ParkedTarget(parked, parked)]
        change = flow.Change(InitramfsToolsBackend(), _where(tmp_path), NO_TANG, staged)
        with pytest.raises(LimError) as excinfo:
            change.commit(lambda: None)
        assert str(parked) in str(excinfo.value)
        assert "keyslot" not in str(excinfo.value)
        assert isinstance(excinfo.value.__cause__, OSError)

    def test_apply_picks_bind_remove_or_the_duplicate_report(self, tmp_path, tang, steps):
        backend, where = InitramfsToolsBackend(), _where(tmp_path)
        for options in (tang.wireguard, replace(NO_TANG, remove=True), NO_TANG):
            flow.Change(backend, where, options, []).apply()
        assert steps == ["bind", "remove", "report"]


class TestImageFlow:
    def _encrypt(self, monkeypatch, tmp_path, options, cmdline):
        session = build_image(tmp_path, InitramfsToolsBackend())
        backend = get_backend("raspios")
        order = []
        for step in ("install_authorized_key", "register_encrypted_root"):
            monkeypatch.setattr(backend, step, lambda *_args: None)
        for step in ("configure_initramfs", "create_initramfs", "rebuild_initramfs"):
            monkeypatch.setattr(backend, step, partial(_record, order, step))

        def configure_bootloader(*_args):
            order.append("configure_bootloader")
            (session.boot_mount_path / "cmdline.txt").write_text(cmdline)

        monkeypatch.setattr(backend, "configure_bootloader", configure_bootloader)
        monkeypatch.setattr(flow, "bind", lambda *args: order.append(("bind", args[1].device)))
        monkeypatch.setattr(encryption, "get_backend", lambda _distribution: backend)
        monkeypatch.setattr(encryption, "install_packages", lambda *_args: None)
        monkeypatch.setattr(encryption, "restrict_boot_mount", lambda _path: None)
        plan = ImagePlan(distribution="raspios", root_filesystem="ext4")
        encryption.configure_encryption(plan, session, tmp_path / "keys", options)
        return order

    def test_the_only_initramfs_holds_the_binding_and_the_config_is_deleted(
        self, monkeypatch, tmp_path, tang
    ):
        order = self._encrypt(monkeypatch, tmp_path, tang.wireguard, "root=/dev/mapper/x\n")
        assert order == [
            "configure_initramfs",
            ("bind", "/dev/sda2"),
            "create_initramfs",
            "configure_bootloader",
        ]
        assert not tang.wireguard.transport_config.exists()

    def test_without_tang_nothing_is_bound(self, monkeypatch, tmp_path):
        order = self._encrypt(monkeypatch, tmp_path, NO_TANG, "root=/dev/mapper/x\n")
        assert order == ["configure_initramfs", "create_initramfs", "configure_bootloader"]
        assert not (tmp_path / "root/etc/lim/boot-files.sha256").exists()

    def test_the_baseline_holds_the_configured_boot_files(self, monkeypatch, tmp_path, tang):
        self._encrypt(monkeypatch, tmp_path, tang.wireguard, "root=/dev/mapper/rootmap\n")
        stored = hashes.read(tmp_path / "root/etc/lim/boot-files.sha256")
        assert stored == hashes.hash_boot_dir(tmp_path / "boot")

    def test_tang_on_an_unencrypted_image_is_refused(self, tang):
        with pytest.raises(LimError, match="--tang-"):
            setup._refuse_tang_without_encryption(ImagePlan(), tang.wireguard)


class TestBootUpdateFlow:
    def _update(self, monkeypatch, tmp_path, options):
        monkeypatch.setattr(system, "real_home", lambda: tmp_path / "home")
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        order = []
        monkeypatch.setattr(backend, "rebuild_initramfs", lambda _root: order.append("rebuild"))
        monkeypatch.setattr(flow, "stage", lambda *args: order.append(("bind", args[1].device)))
        boot_update.update_image(make_options(), session, backend, options)
        return order

    @pytest.mark.usefixtures("fake_runner")
    def test_binds_before_the_rebuild_and_deletes_the_config_after(
        self, monkeypatch, tmp_path, tang
    ):
        order = self._update(monkeypatch, tmp_path, tang.wireguard)
        assert order == [("bind", "/dev/sda2"), "rebuild"]
        assert not tang.wireguard.transport_config.exists()

    @pytest.mark.usefixtures("fake_runner")
    def test_a_failed_bind_keeps_the_config(self, monkeypatch, tmp_path, tang):
        def fail(*_args):
            raise LimError("clevis luks bind failed")

        monkeypatch.setattr(system, "real_home", lambda: tmp_path / "home")
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        monkeypatch.setattr(flow, "stage", fail)
        with pytest.raises(LimError, match="clevis luks bind failed"):
            boot_update.update_image(make_options(), session, backend, tang.wireguard)
        assert tang.wireguard.transport_config.exists()

    def test_duplicates_without_the_advertisement_are_refused_before_any_write(
        self, monkeypatch, tmp_path, tang, luks
    ):
        monkeypatch.setattr(system, "real_home", lambda: tmp_path / "home")
        backend = InitramfsToolsBackend()
        session = build_image(tmp_path, backend)
        old = {"keys": [{"kty": "EC", "x": "old"}]}
        luks.add(1, ("http://192.168.7.9:7500", "http://10.8.0.1:7500"), old)
        luks.add(2, ("http://192.168.7.9:7500", "http://10.8.0.1:7500"), old)
        with pytest.raises(LimError, match="keyslots 1, 2"):
            boot_update.update_image(make_options(), session, backend, tang.wireguard)
        assert luks.actions() == []
        assert not (tmp_path / "home").exists()
        assert tang.wireguard.transport_config.exists()

    @pytest.mark.parametrize(("duplicates", "exits"), [(True, True), (False, False)])
    def test_check_reports_duplicates_without_a_change(
        self, monkeypatch, tmp_path, duplicates, exits
    ):
        session = build_image(tmp_path, InitramfsToolsBackend())
        for name in ("decrypt_root_read_only", "mount_partitions_read_only"):
            monkeypatch.setattr(session, name, lambda: None)
        monkeypatch.setattr(boot_update.files, "report", lambda *_args: True)
        monkeypatch.setattr(binding, "report_duplicates", lambda _device: duplicates)
        if exits:
            with pytest.raises(SystemExit):
                boot_update._check(make_options(check=True), session)
        else:
            boot_update._check(make_options(check=True), session)
