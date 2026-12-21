from dataclasses import dataclass, replace

import pytest

from lim.core import runner, system
from lim.core.errors import LimError
from lim.image.initramfs import transport
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.update import run as boot_update
from lim.image.security.tang import flow
from lim.image.security.tang.options import NO_TANG, TangOptions
from lim.image.session import ImageSession
from tests.unit.image.initramfs.boot_update_image import build_image, make_options
from tests.unit.image.tang.conftest import FakeLuks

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
        monkeypatch.setattr(image.backend, "rebuild_initramfs", _fail)
        with pytest.raises(LimError, match="restored the backup"):
            image.update()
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

    def test_a_failed_commit_still_finishes_the_update(self, image, monkeypatch):
        monkeypatch.setattr(image.backend, "rebuild_initramfs", lambda _root: None)
        image.luks.failing.add("unbind")
        image.update()
        assert sorted(image.luks.slots) == [0, 1, 2]
        assert not image.options.transport_config.exists()
