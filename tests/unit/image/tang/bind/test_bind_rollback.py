import os
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from lim.core import runner, system
from lim.core.errors import LimError
from lim.image.initramfs import transport
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.update import run as boot_update
from lim.image.security import unlock
from lim.image.security.tang import flow, hashes
from lim.image.security.tang.options import NO_TANG, TangOptions
from lim.image.session import ImageSession
from tests.unit.image.initramfs.boot_update_image import (
    KEPT_ONION,
    build_image,
    make_options,
)
from tests.unit.image.tang.conftest import FakeLuks
from tests.unit.image.tang.tamper.conftest import (
    leave_failed_transaction,
    tamper_found,
    watch_image,
)

URLS = ("http://192.168.7.9:7500", "http://10.8.0.1:7500")
OLD_ADV = {"keys": [{"kty": "EC", "alg": "ES512", "x": "old"}]}


@dataclass(frozen=True)
class Image:
    session: ImageSession
    backend: InitramfsToolsBackend
    luks: FakeLuks
    options: TangOptions

    def update(self) -> None:
        boot_update.update_image(make_options(), self.session, self.backend, self.options)

    def unbound(self) -> list[int]:
        return [int(cmd[cmd.index("-s") + 1]) for cmd in self.luks.commands if "unbind" in cmd]


@pytest.fixture
def routed(monkeypatch, fake_runner, luks):
    def run(cmd, **options):
        target = luks if "luks" in [str(part) for part in cmd] else fake_runner
        return target.run(cmd, **options)

    def output(cmd, **options):
        parts = [str(part) for part in cmd]
        target = luks if "luks" in parts or "luksDump" in parts else fake_runner
        return target.output(cmd, **options)

    monkeypatch.setattr(runner, "run", run)
    monkeypatch.setattr(runner, "output", output)
    luks.add(1, URLS, OLD_ADV)
    return luks


@pytest.fixture
def image(monkeypatch, tmp_path, routed, bind, wireguard_config):
    monkeypatch.setattr(system, "real_home", lambda: tmp_path / "home")
    backend = InitramfsToolsBackend()
    monkeypatch.setattr(flow, "install_packages", lambda *_args: None)
    monkeypatch.setattr(flow.package_hooks, "install", lambda *_args: None)
    monkeypatch.setattr(backend, "install_tang_transport", lambda *_args: None)
    return Image(build_image(tmp_path, backend), backend, routed, bind(wireguard_config))


@pytest.fixture
def removing(image):
    target = image.session.root_mount_path / transport.STAGING_DIR / transport.UNLOCK_TARGET
    target.parent.mkdir(parents=True)
    target.write_text("disk-a 1 rootmap\n")
    return replace(image, options=replace(NO_TANG, remove=True)), target


def _fail(_root):
    raise OSError("rebuild failed")


class TestTwoPhaseRemove:
    def test_a_failed_rebuild_keeps_the_slot_and_the_unlock_target(self, removing, monkeypatch):
        image, target = removing
        failure = OSError("rebuild failed")

        def fail(_root):
            raise failure

        monkeypatch.setattr(image.backend, "rebuild_initramfs", fail)
        with pytest.raises(LimError) as excinfo:
            image.update()
        assert excinfo.value.__cause__ is failure
        assert image.unbound() == []
        assert sorted(image.luks.slots) == [0, 1]
        assert target.read_text() == "disk-a 1 rootmap\n"

    def test_the_slot_goes_after_a_rebuild_without_the_unlock_target(self, removing, monkeypatch):
        image, target = removing
        at_rebuild = []
        monkeypatch.setattr(
            image.backend,
            "rebuild_initramfs",
            lambda _root: at_rebuild.append((sorted(image.luks.slots), target.exists())),
        )
        image.update()
        assert at_rebuild == [([0, 1], False)]
        assert sorted(image.luks.slots) == [0]
        assert list(target.parent.iterdir()) == []

    def test_a_failed_slot_removal_still_deletes_the_parked_target(self, removing):
        image, target = removing
        image.luks.failing.add("unbind")
        with pytest.raises(LimError, match=r"keyslot\(s\) 1 of "):
            image.update()
        assert list(target.parent.iterdir()) == []


class TestTwoPhaseBind:
    def test_a_failed_rebuild_removes_the_new_slot_and_keeps_the_old(self, image, monkeypatch):
        monkeypatch.setattr(image.backend, "rebuild_initramfs", _fail)
        with pytest.raises(LimError, match="restored the backup"):
            image.update()
        assert image.unbound() == [2]
        assert sorted(image.luks.slots) == [0, 1]

    def test_the_old_slot_goes_only_after_the_rebuild(self, image, monkeypatch):
        at_rebuild = []
        monkeypatch.setattr(
            image.backend,
            "rebuild_initramfs",
            lambda _root: at_rebuild.append(sorted(image.luks.slots)),
        )
        image.update()
        assert at_rebuild == [[0, 1, 2]]
        assert image.unbound() == [1]
        assert sorted(image.luks.slots) == [0, 2]

    def test_a_failed_abort_says_the_old_slot_stays(self, image, monkeypatch):
        monkeypatch.setattr(image.backend, "rebuild_initramfs", _fail)
        image.luks.failing.add("unbind")
        with pytest.raises(LimError, match="old keyslot stays"):
            image.update()
        assert sorted(image.luks.slots) == [0, 1, 2]


@pytest.fixture
def tor_tang(image, home, monkeypatch):
    root, boot = image.session.root_mount_path, image.session.boot_mount_path
    hash_file = watch_image(root, Path("/boot"))
    (boot / "cmdline.txt").write_text("root=/dev/mapper/x\n")
    (boot / "config.txt").write_text("auto_initramfs=1\n")
    hashes.write(hash_file, hashes.hash_boot_dir(boot))
    unlock.save_record(home, os.getuid(), os.getgid(), "pi", {"target": KEPT_ONION, "key": "/k"})
    seen = []

    def tang_install(_family, _root, _names):
        stored = hashes.read(hash_file)
        found = tamper_found(root, stored, hashes.hash_boot_dir(boot))
        seen.append((found, stored["cmdline.txt"]))

    monkeypatch.setattr(flow, "install_packages", tang_install)
    monkeypatch.setattr(image.backend, "rebuild_initramfs", lambda _root: None)
    return image, seen


def _tor_and_tang(image):
    options = make_options(add_tor_unlock=True)
    boot_update.update_image(options, image.session, image.backend, image.options)


class TestTorEditBeforeTangInstall:
    def test_the_tang_install_sees_the_tor_edit_of_cmdline_accepted(self, tor_tang):
        image, seen = tor_tang
        old = hashes.hash_boot_dir(image.session.boot_mount_path)["cmdline.txt"]
        _tor_and_tang(image)
        edited = hashes.hash_boot_dir(image.session.boot_mount_path)["cmdline.txt"]
        assert edited != old
        assert seen == [((), edited)]

    @pytest.mark.parametrize("name", ["config.txt", "cmdline.txt"])
    def test_a_foreign_edit_before_the_tor_edit_stays_a_tamper_finding(
        self, tor_tang, monkeypatch, name
    ):
        image, seen = tor_tang

        def foreign(*_args):
            (image.session.boot_mount_path / name).write_text("init=/bin/sh\n")

        monkeypatch.setattr(image.backend, "install_tor_packages", foreign)
        _tor_and_tang(image)
        assert [found for found, _ in seen] == [(name,)]


class TestFailedKeyslotRemoval:
    def test_the_boot_side_is_recorded_and_the_run_fails_naming_the_slot(self, tor_tang, home):
        image, _ = tor_tang
        image.luks.failing.add("unbind")
        with pytest.raises(LimError, match=r"keyslot\(s\) 1 of "):
            _tor_and_tang(image)
        record = unlock.read_record(unlock.records_dir(home) / "pi.json")
        assert record["unlock_command"] == image.backend.unlock_command()
        assert sorted(image.luks.slots) == [0, 1, 2]
        assert not image.options.transport_config.exists()

    @pytest.mark.parametrize(
        "case",
        [
            (boot_update.boot_files, "take_over", LimError("take over failed")),
            (boot_update.backup, "restore_resolver", OSError("resolver failed")),
        ],
    )
    def test_a_failed_finish_keeps_the_slot_in_the_one_error(self, tor_tang, monkeypatch, case):
        image, _ = tor_tang
        module, name, error = case
        image.luks.failing.add("unbind")

        def fail(*_args):
            raise error

        monkeypatch.setattr(module, name, fail)
        with pytest.raises(LimError, match=r"keyslot\(s\) 1 of ") as excinfo:
            _tor_and_tang(image)
        assert str(error) in str(excinfo.value)
        assert isinstance(excinfo.value.__cause__, LimError)
        assert "keyslot(s) 1 of " in str(excinfo.value.__cause__)
        assert not image.options.transport_config.exists()


@pytest.fixture
def stale_tang(tor_tang, monkeypatch):
    image, _ = tor_tang
    leave_failed_transaction(image.session.root_mount_path, {}, monkeypatch)
    stale = image.session.boot_mount_path / "initrd.img-stale"
    stale.write_bytes(b"initrd the rebuild never writes")
    return image


class TestStaleInitrd:
    def test_a_stale_initrd_undoes_the_bind_and_restores_the_boot_side(self, stale_tang):
        boot = hashes.hash_boot_dir(stale_tang.session.boot_mount_path)
        with pytest.raises(LimError):
            stale_tang.update()
        assert stale_tang.unbound() == [2]
        assert sorted(stale_tang.luks.slots) == [0, 1]
        assert hashes.hash_boot_dir(stale_tang.session.boot_mount_path) == boot
